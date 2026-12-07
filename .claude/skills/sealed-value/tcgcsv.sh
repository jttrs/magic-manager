#!/usr/bin/env bash
# tcgcsv.com API wrapper — free, no-auth TCGplayer price mirror.
#
# tcgcsv.com republishes TCGplayer's public price + product data keyed by
# TCGplayer's own categoryId (Magic = 1) and groupId (== MTGJSON's
# tcgplayerGroupId). We use it for SEALED product market prices, which
# MTGJSON's own price feed does not carry.
#
# Usage:
#   tcgcsv.sh prices <groupId> [categoryId=1]   # all products' prices in a group
#   tcgcsv.sh products <groupId> [categoryId=1]  # product metadata (names) in a group
#   tcgcsv.sh raw '/tcgplayer/1/1293/prices'     # arbitrary path
#
# Caches responses for 24h and paces requests. All output is the raw JSON body.
# Exits non-zero with a message on HTTP errors.

set -euo pipefail

UA='ClaudeCode-magic-manager-SealedValue/1.0 (respectful cached client)'
CACHE_DIR="${TCGCSV_CACHE_DIR:-${TMPDIR:-/tmp}/tcgcsv-cache}"
STATE_DIR="${TCGCSV_STATE_DIR:-${TMPDIR:-/tmp}/tcgcsv-state}"
CACHE_TTL_SECONDS=${TCGCSV_CACHE_TTL:-86400}   # 24h
GAP_MS=250
ARCHIVE_GAP_MS=${TCGCSV_ARCHIVE_GAP_MS:-5000}   # daily archives are ~3 MB each: wait 5 s after each one ENDS
ARCHIVE_BACKOFF_S=300                         # after a 429 on an archive, stop for 5 min
LAST_CALL_FILE="$STATE_DIR/last_call_ms"
LOCK_FILE="$STATE_DIR/lock"

mkdir -p "$CACHE_DIR" "$STATE_DIR"

RL_NAME=tcgcsv.sh
# shellcheck source=../_lib/ratelimit.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../_lib/ratelimit.sh"

sha() { python3 -c 'import sys,hashlib; print(hashlib.sha256(sys.stdin.read().encode()).hexdigest())'; }

call_api() {
  # $1 = path (e.g. /tcgplayer/1/1293/prices)
  local path="$1"
  local url="https://tcgcsv.com${path}"

  local cache_key cache_file
  cache_key=$(printf '%s' "$url" | sha)
  cache_file="$CACHE_DIR/$cache_key.json"

  if [ -f "$cache_file" ]; then
    local age
    age=$(( $(date +%s) - $(stat -f %m "$cache_file" 2>/dev/null || stat -c %Y "$cache_file") ))
    if [ "$age" -lt "$CACHE_TTL_SECONDS" ]; then
      cat "$cache_file"
      return 0
    fi
  fi

  rl_reserve $GAP_MS

  local tmp_body http_code
  tmp_body=$(mktemp)
  # shellcheck disable=SC2064
  trap "rm -f '$tmp_body'" EXIT

  http_code=$(curl -sS \
    -H "User-Agent: $UA" \
    -H 'Accept: application/json' \
    -o "$tmp_body" \
    -w '%{http_code}' \
    "$url") || {
      echo "tcgcsv.sh: curl failed for $url" >&2
      exit 4
    }

  if [ "$http_code" -ge 400 ]; then
    cat "$tmp_body"
    echo "tcgcsv.sh: HTTP $http_code from $url" >&2
    exit 6
  fi

  cp "$tmp_body" "$cache_file"
  cat "$tmp_body"
}

cmd="${1:-}"; shift || true
case "$cmd" in
  prices)
    group="${1:-}"; cat_id="${2:-1}"
    [ -z "$group" ] && { echo "usage: tcgcsv.sh prices <groupId> [categoryId=1]" >&2; exit 1; }
    call_api "/tcgplayer/${cat_id}/${group}/prices"
    ;;
  products)
    group="${1:-}"; cat_id="${2:-1}"
    [ -z "$group" ] && { echo "usage: tcgcsv.sh products <groupId> [categoryId=1]" >&2; exit 1; }
    call_api "/tcgplayer/${cat_id}/${group}/products"
    ;;
  raw)
    path="${1:-}"
    [ -z "$path" ] && { echo "usage: tcgcsv.sh raw '/tcgplayer/1/1293/prices'" >&2; exit 1; }
    call_api "$path"
    ;;
  archive)
    # Daily TCGplayer price archive (immutable; tcgcsv asks that each is
    # downloaded at most once, so it lands in a DURABLE dir, never re-fetched).
    # Prints the local path. Exit 5 = no archive for that day (404); 7 = HTTP
    # 429 (a backoff window is recorded); 3 = still inside that window.
    day="${1:-}"; dest="${2:-}"
    if ! printf '%s' "$day" | grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' || [ -z "$dest" ]; then
      echo "usage: tcgcsv.sh archive <YYYY-MM-DD> <dest_dir>" >&2; exit 1
    fi
    mkdir -p "$dest"
    out="$dest/prices-${day}.ppmd.7z"
    if [ -s "$out" ]; then echo "$out"; exit 0; fi
    # Archives only: their own backoff file (a 429 here must not blank the sealed
    # price lookups above) and an end-to-start gap (set after the download).
    BACKOFF_FILE="$STATE_DIR/archive_backoff_until"
    LAST_CALL_FILE="$STATE_DIR/archive_last_call_ms"
    LOCK_FILE="$STATE_DIR/archive_lock"
    rl_reserve $ARCHIVE_GAP_MS          # exits 3 inside a 429 backoff window
    part="$out.part.$$"
    trap 'rm -f "$part"' EXIT
    http_code=$(curl -sS -L --connect-timeout 30 --max-time 600 -H "User-Agent: $UA" \
      -o "$part" -w '%{http_code}' \
      "https://tcgcsv.com/archive/tcgplayer/prices-${day}.ppmd.7z") || {
        echo "tcgcsv.sh: curl failed for archive $day" >&2; rl_now_ms > "$LAST_CALL_FILE"; exit 4; }
    rl_now_ms > "$LAST_CALL_FILE"   # the next download waits ARCHIVE_GAP_MS from NOW (end-to-start)
    if [ "$http_code" = "404" ]; then
      echo "tcgcsv.sh: no archive for $day" >&2; exit 5
    fi
    if [ "$http_code" = "429" ]; then
      rl_set_backoff $ARCHIVE_BACKOFF_S
      echo "tcgcsv.sh: HTTP 429 for archive $day — rate limited, backing off ${ARCHIVE_BACKOFF_S}s. Do NOT retry sooner." >&2
      exit 7
    fi
    if [ "$http_code" -ge 400 ]; then
      echo "tcgcsv.sh: HTTP $http_code for archive $day" >&2; exit 6
    fi
    # an archive is a 7z file: refuse to cache anything else (an error page served as 200)
    if [ "$(head -c 2 "$part")" != "7z" ]; then
      echo "tcgcsv.sh: archive $day is not a 7z file (HTTP $http_code)" >&2; exit 6
    fi
    mv "$part" "$out"
    echo "$out"
    ;;
  *)
    cat >&2 <<EOF
tcgcsv.sh: unknown subcommand '$cmd'
Subcommands:
  prices   <groupId> [categoryId=1]   all products' prices in a TCGplayer group
  products <groupId> [categoryId=1]   product metadata (names) in a group
  raw      '/tcgplayer/1/1293/prices' arbitrary path
  archive  <YYYY-MM-DD> <dest_dir>    daily price archive (.ppmd.7z, durable)
EOF
    exit 1
    ;;
esac

#!/usr/bin/env bash
# PreToolUse Bash hook: card price history is kept forever (owner decision,
# 2026-12-26; CLAUDE.md core rule 6). Blocks commands that would remove the
# downloaded archives (db/price-archive/) or delete stored prices with raw SQL.
# The app's own connections refuse the SQL too (db.Connection).
#
# Exits 0 always; when blocking, emits permissionDecision=deny with the reason.

set -euo pipefail

python3 -c '
import json, re, sys
try:
    cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
except ValueError:
    sys.exit(0)
cmd = cmd.replace("\\\n", " ")  # a command continued over lines
rm = r"\b(rm|rmdir|unlink|shred|trash|truncate|mv)\b"
files = (re.search(rm + r"[^;&|\n]*price-archive", cmd)
         or re.search(r"\bcd\b[^;&|\n]*price-archive.*?" + rm, cmd, re.S)
         or re.search(r"\bfind\b[^;&|\n]*price-archive[^;&\n]*(-delete|\brm\b)", cmd)
         # the copies on GitHub (release price-files-<year>)
         or re.search(r"\bgh\s+release\s+(delete|delete-asset|upload\b[^;&|\n]*--clobber)\b[^;&|\n]*price-files", cmd)
         or re.search(r"\bgh\s+release\s+upload\b[^;&|\n]*price-files[^;&|\n]*--clobber", cmd)
         or re.search(r"rmtree\([^)]*price-archive", cmd)
         # the whole db folder, or every git-ignored file (db/ is ignored)
         or re.search(r"\brm\s+(-\S+\s+)*[^;&|\n]*(?<![\w.-])db/?(\s|$|[;&|])", cmd)
         or re.search(r"\bgit\b[^;&|\n]*\bclean\s[^;&|\n]*-\w*[xX]", cmd))
sql = (re.search(r"\b(sqlite3|python3?)\b", cmd)
       and re.search(r"\b(delete\s+from|drop\s+table(\s+if\s+exists)?)\s+[\\\"`\[]*(\w+[\\\"`\]]*\.)?[\\\"`\[]*"
                     r"(card_price_history|price_series|price_history_days)\b", cmd, re.I))
if files or sql:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "Card price history is kept forever (CLAUDE.md core rule 6): never delete stored "
        "prices or the downloaded files in db/price-archive/ (or the db folder), not even to save space. To add missing days run "
        "`uv run mm prices capture`. If the owner really wants something removed, ask them to run it themselves."}}))
'

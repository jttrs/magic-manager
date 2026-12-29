"""FastAPI app: the web adapter over ``magic_manager.api``.

Routes only marshal — every computation is an ``api`` call. Read endpoints are
plain ``def`` (FastAPI runs them in a threadpool, matching the sync engine);
long-running work goes through the generic job chassis
(``POST /api/jobs/{name}`` → ``GET /api/jobs/{id}/events`` SSE).

When ``web/dist`` exists (``npm run build``), it is served as the SPA with an
index.html fallback so client-side routes deep-link.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from .. import api, sets as sets_mod, tabs as tabs_engine, undo as undo_engine, cart as cart_engine, deck_edit, edhrec as edhrec_engine, features as features_engine, scryfall, mtgjson
from .. import auth, collection_sync, count_edit, db, ingest as ingest_mod, layout as layout_mod, purchases as purchases_engine, userfiles
from ..api import purchases as purchases_api
from ..api import collection_import as collection_import_api, companion as companion_api, deals as deals_api, price_trends as price_trends_api, undo as undo_api, cart as cart_api, cards as cards_api, collection as collection_api, explore as explore_api, decks as decks_api, edhrec as edhrec_api, ingest as ingest_api, jobs as jobs_api, market as market_api, trueup as trueup_api, history as history_api, combos as combos_api, card_earmarks as card_earmarks_api, card_functions as card_functions_api, art as art_api, oracle_tags as oracle_tags_api, jumpstart as jumpstart_api, surf as surf_api
from ..api.ids import DeckFileName, SetCode
from .runtime import TERMINAL, JobManager, JobsBusy, JobsTooMany
from . import account_routes, analytics_routes, auth_routes, flag_routes, prefs_routes, scraper_routes, security, sitecheck, telemetry
from ..analytics import store as analytics_store

REPO_ROOT = Path(__file__).resolve().parents[3]
DIST_DIR = REPO_ROOT / "web" / "dist"


class JobSpecOut(BaseModel):
    name: str
    title: str
    description: str
    mutates: bool
    input_schema: dict


class JobOut(BaseModel):
    id: str
    name: str
    title: str
    inputs: dict
    status: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    progress: dict | None
    summary: str | None
    artifacts: list[dict]
    error: str | None
    error_code: str | None = None


async def _prune_analytics_daily() -> None:
    """Analytics retention: prune at startup, then once a day (docs/analytics.md)."""
    while True:
        try:
            await asyncio.to_thread(analytics_store.prune)
        except Exception as e:  # noqa: BLE001 — retention must never take the app down
            logging.getLogger("magic_manager.web").warning("analytics prune failed: %s: %s", type(e).__name__, e)
        await asyncio.sleep(24 * 60 * 60)


def _migrate_split_files() -> None:
    """Split layout: bring the catalog and every user file to this code's schema
    before serving (each file is snapshotted before it changes)."""
    if db.layout_kind() != "split":
        return
    log = logging.getLogger("magic_manager.web")
    report = userfiles.migrate_all(db.data_dir())
    applied = {k: v for k, v in report.users.items() if v}
    if report.catalog or applied:
        log.info("migrated catalog %s and %d user file(s)", report.catalog, len(applied))
    for name, why in report.failed.items():
        log.error("user file %s could not be migrated (that user can't sign in until it is fixed): %s", name, why)


def create_app(*, serve_frontend: bool = True) -> FastAPI:
    # Hosted: every connection must belong to a bound (signed-in) user — fail closed.
    layout_mod.set_strict(auth.hosted())
    manager = JobManager()
    # One restore point per user, taken before the first write of each of their sessions.
    guards = undo_engine.SessionGuards()

    def write(label: str):
        def begin(request: Request) -> None:
            guard = guards.current()
            if guard.begin(label):
                request.state.undo_session = guard
        return Depends(begin)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await asyncio.to_thread(_migrate_split_files)
        await manager.startup()
        pruning = asyncio.create_task(_prune_analytics_daily())
        yield
        pruning.cancel()
        await manager.shutdown()

    hosted = auth.hosted()
    # Hosted: no interactive API docs or schema (scripts/dump_openapi.py builds the
    # schema offline from app.openapi(), which doesn't need the route).
    docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if hosted else {}
    app = FastAPI(title="magic-manager", version="0.1.0", lifespan=lifespan,
                  generate_unique_id_function=lambda route: route.name, **docs)
    app.state.jobs = manager
    app.state.undo_guards = guards
    assert api  # registers jobs
    _live = Depends(security.live_fetch)  # hosted: per-user limit on live third-party reads
    # Writes only from this app's own pages: a browser marks every request with
    # Sec-Fetch-Site, so a POST from another website (or another localhost
    # port) is refused before it reaches a route. Non-browser clients (CLI,
    # tests) send no header and pass. See docs/browser-companion-security.md.
    # Added before telemetry so telemetry wraps it: the refusal carries a request id.
    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            if (site := sitecheck.cross_site(request)) is not None:
                request.state.error_code = sitecheck.CODE
                return JSONResponse(status_code=403, content={
                    "detail": sitecheck.message(site), "code": sitecheck.CODE,
                    "request_id": getattr(request.state, "request_id", None)})
        return await call_next(request)

    # Hosted mode only (MM_MODE=hosted): sign-in routes + the session/CSRF gate,
    # inside telemetry so refusals carry a request id. Local mode: nothing.
    auth_routes.install(app)
    telemetry.install(app)

    # Settle the session restore point by the request's outcome: a refused
    # request (4xx) wrote nothing, so it must not rotate the one slot.
    @app.middleware("http")
    async def undo_session(request: Request, call_next):
        try:
            response = await call_next(request)
        except BaseException:
            _settle(request, wrote=True)
            raise
        _settle(request, wrote=not 400 <= response.status_code < 500)
        return response

    # Hosted: security headers on EVERY response (added last = outermost, so error
    # bodies, refusals and the SPA all carry them).
    if hosted:
        app.add_middleware(security.SecurityHeaders, public_origin=app.state.public_origin)

    def _settle(request: Request, *, wrote: bool) -> None:
        # Synchronous (a rename or unlink): an await could be cancelled with a
        # disconnected request and leave the guard's in-flight count stuck.
        guard = getattr(request.state, "undo_session", None)
        if guard is not None:
            request.state.undo_session = None
            guard.end(wrote)
    app.include_router(analytics_routes.router)
    app.include_router(account_routes.router)
    app.include_router(scraper_routes.router)
    app.include_router(flag_routes.router)
    app.include_router(prefs_routes.router)

    # ---------- jobs chassis ----------

    @app.get("/api/jobs/specs", response_model=list[JobSpecOut], tags=["jobs"])
    def job_specs():
        return [
            JobSpecOut(name=s.name, title=s.title, description=s.description,
                       mutates=s.mutates, input_schema=s.input_model.model_json_schema())
            for s in jobs_api.all_specs()
        ]

    @app.post("/api/jobs/{name}", response_model=JobOut, status_code=202, tags=["jobs"])
    async def submit_job(name: str, body: dict):
        try:
            spec = jobs_api.get(name)
            jobs_api.require_allowed(spec)  # catalog-wide jobs: admins only when hosted
            spec.input_model.model_validate(body)  # refuse bad input before touching the restore point
            guard = guards.current()
            begun = spec.mutates and await asyncio.to_thread(guard.begin, f"before {spec.title.lower()}")
            rec = None
            try:
                rec = await manager.submit(name, body)
            finally:
                if begun:
                    await asyncio.to_thread(guard.end, rec is not None)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValidationError as e:
            raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e
        except JobsBusy as e:  # the account is being deleted
            raise HTTPException(409, f"Can't start a job while {e.title}.") from e
        except JobsTooMany as e:
            raise HTTPException(429, {"code": JobsTooMany.error_code, "message": str(e)}) from e
        except jobs_api.JobNotAllowed as e:
            raise HTTPException(403, {"code": jobs_api.ADMIN_ONLY_CODE, "message": str(e)}) from e
        return rec.public()

    @app.get("/api/jobs", response_model=list[JobOut], tags=["jobs"])
    def list_jobs():
        return [r.public() for r in manager.list()]

    @app.get("/api/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
    def get_job(job_id: str):
        try:
            return manager.get(job_id).public()
        except KeyError as e:
            raise HTTPException(404, f"unknown job {job_id!r}") from e

    def visible_job(job_id: str) -> str:
        # A dependency, so the 404 is sent before the stream starts (raising inside
        # the generator became a 500). Another user's job is "unknown" too.
        try:
            manager.get(job_id)
        except KeyError as e:
            raise HTTPException(404, f"unknown job {job_id!r}") from e
        return job_id

    @app.get("/api/jobs/{job_id}/events", response_class=EventSourceResponse, tags=["jobs"])
    async def job_events(request: Request, job_id: str = Depends(visible_job)) -> AsyncIterable[ServerSentEvent]:
        seen = int(request.headers.get("last-event-id") or 0)
        q = manager.subscribe(job_id)  # subscribe BEFORE reading history: no missed wake-ups
        try:
            # History is the source of truth; the queue only signals "new events".
            # Replays everything after Last-Event-ID, then streams until the
            # terminal status event.
            while True:
                for ev in manager.events_after(job_id, seen):
                    seen = ev.seq
                    yield ServerSentEvent(data=ev.data, event=ev.type, id=str(ev.seq))
                    if ev.type == "status" and ev.data.get("status") in TERMINAL:
                        return  # the terminal status is always the final event
                await q.get()
        finally:
            manager.unsubscribe(job_id, q)

    # ---------- EDHREC ----------

    @app.get("/api/edhrec/commanders", response_model=list[edhrec_api.CommanderOption], tags=["edhrec"])
    def commanders(q: Annotated[str, Query(min_length=1)], limit: int = 20):
        return edhrec_api.search_commanders(q, limit=limit)

    @app.get("/api/edhrec/compare", response_model=edhrec_api.CompareOut, tags=["edhrec"], dependencies=[_live])
    def compare(a: Annotated[str, Query(min_length=1)], b: Annotated[str | None, Query(min_length=1)] = None):
        try:
            return edhrec_api.compare(a, b)
        except edhrec_engine.EdhrecError as e:
            raise HTTPException(422, str(e)) from e
        except scryfall.ScryfallError as e:
            raise HTTPException(502, f"Scryfall lookup failed: {e}") from e

    # ---------- explore ----------

    @app.get("/api/explore/search", response_model=list[explore_api.CardOptionOut], tags=["explore"])
    def explore_search(q: Annotated[str, Query(min_length=1)], limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return explore_api.search(q, limit=limit)

    @app.get("/api/explore/card", response_model=explore_api.CardExploreOut, tags=["explore"], dependencies=[_live])
    def explore_card(a: Annotated[str, Query(min_length=1)], b: Annotated[str | None, Query(min_length=1)] = None):
        try:
            return explore_api.card(a, b)
        except edhrec_engine.EdhrecError as e:
            raise HTTPException(422, str(e)) from e
        except scryfall.ScryfallError as e:
            raise HTTPException(502, f"Scryfall lookup failed: {e}") from e

    @app.get("/api/explore/ranking", response_model=explore_api.RankingOut, tags=["explore"])
    def explore_ranking(q: Annotated[explore_api.RankingPageQuery, Query()]):
        """A cached EDHREC ranking joined to your collection (never fetches —
        ``cached: false`` means run the ``edhrec.rankings`` job)."""
        try:
            return explore_api.ranking(q)
        except edhrec_engine.EdhrecError as e:
            raise HTTPException(422, str(e)) from e
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/explore/ranking/options", response_model=explore_api.RankingOptionsOut, tags=["explore"])
    def explore_ranking_options():
        return explore_api.ranking_options()

    # ---------- deals (internal) ----------

    @app.get("/api/deals/tabs", response_model=deals_api.OpenTabsOut, tags=["deals"])
    def deals_tabs(browser: Annotated[Literal["chrome", "safari"], Query()] = "chrome"):
        try:
            return deals_api.open_tabs(browser)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except tabs_engine.TabsUnavailable as e:
            raise HTTPException(503, str(e)) from e

    @app.post("/api/deals/match", response_model=deals_api.PriceOut, tags=["deals"], dependencies=[write("before confirming a listing")])
    def deals_match(req: deals_api.ConfirmIn):
        try:
            return deals_api.confirm(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.post("/api/deals/watch", response_model=deals_api.WatchOut, tags=["deals"], dependencies=[write("before watching a product")])
    def deals_watch(req: deals_api.WatchIn):
        try:
            return deals_api.watch(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except (LookupError, ValueError) as e:
            raise HTTPException(422, str(e)) from e

    @app.delete("/api/deals/watch", response_model=deals_api.WatchOut, tags=["deals"], dependencies=[write("before unwatching a product")])
    def deals_unwatch(url: Annotated[str, Query(min_length=8)]):
        try:
            return deals_api.unwatch(url)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.put("/api/deals/target", response_model=deals_api.TargetOut, tags=["deals"], dependencies=[write("before setting a price target")])
    def deals_set_target(req: deals_api.TargetIn):
        try:
            return deals_api.set_target(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except (ValueError, sqlite3.IntegrityError) as e:
            raise HTTPException(422, str(e)) from e

    @app.delete("/api/deals/target", status_code=204, tags=["deals"], dependencies=[write("before clearing a price target")])
    def deals_clear_target(product_id: Annotated[int, Query()]):
        try:
            deals_api.clear_target(product_id)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.get("/api/deals/watched", response_model=list[deals_api.WatchedOut], tags=["deals"])
    def deals_watched():
        try:
            return deals_api.watched()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    # ---------- undo (one restore point) ----------

    @app.get("/api/undo", response_model=undo_api.UndoOut | None, tags=["undo"])
    def undo_info():
        return undo_api.info()

    @app.post("/api/undo/restore", response_model=undo_api.UndoOut, tags=["undo"])
    def undo_restore():
        try:
            with manager.no_mutating_jobs(), guards.current().restoring():
                return undo_api.restore()
        except JobsBusy as e:
            raise HTTPException(409, f"Wait for “{e.title}” to finish, then restore.") from e
        except undo_engine.UndoError as e:
            raise HTTPException(409, str(e)) from e

    # ---------- features + cart (internal) ----------

    @app.get("/api/features", response_model=cart_api.FeaturesOut, tags=["features"])
    def features_route():
        return cart_api.flags()

    @app.get("/api/cart/setup", response_model=cart_api.CartSetupOut, tags=["cart"])
    def cart_setup():
        try:
            return cart_api.setup()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.post("/api/cart/check", response_model=cart_api.CartAuditOut, tags=["cart"])
    def cart_check(req: cart_api.CartIn):
        try:
            return cart_api.check(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except (cart_engine.CartFormatError, LookupError) as e:
            raise HTTPException(422, str(e)) from e

    # ---------- browser companion (internal) ----------

    def _companion_failure(e: companion_api.CompanionFailure) -> HTTPException:
        return HTTPException(422, e.body)

    @app.get("/api/companion", response_model=companion_api.CompanionOut, tags=["companion"])
    def companion_info():
        try:
            return companion_api.info()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.get("/api/companion/extension.zip", tags=["companion"], response_class=Response)
    def companion_zip():
        try:
            data = companion_api.extension_zip()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="magic-manager-companion.zip"'})

    @app.get("/api/companion/bookmarklet", response_model=companion_api.BookmarkletOut, tags=["companion"])
    def companion_bookmarklet():
        try:
            return companion_api.bookmarklet()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.post("/api/cart/lines", response_model=cart_api.CartAuditOut, tags=["cart"])
    def cart_lines(req: companion_api.CartLinesIn):
        try:
            return companion_api.check_lines(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except companion_api.CompanionFailure as e:
            raise _companion_failure(e) from e

    @app.post("/api/deals/tabs", response_model=deals_api.OpenTabsOut, tags=["deals"])
    def deals_supplied_tabs(req: companion_api.TabsIn):
        try:
            return companion_api.tabs(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e

    @app.post("/api/ingest/deck-from-browser", response_model=ingest_api.ResolveOut, tags=["ingest"])
    def ingest_deck_from_browser(req: companion_api.DeckFromBrowserIn):
        try:
            return companion_api.deck_lines(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except companion_api.CompanionFailure as e:
            raise _companion_failure(e) from e

    @app.post("/api/collection/import/preview", response_model=collection_import_api.CollectionPreviewOut, tags=["collection"])
    def collection_import_preview(req: collection_import_api.CollectionReadIn):
        try:
            return collection_import_api.preview(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except companion_api.CompanionFailure as e:
            raise _companion_failure(e) from e

    @app.post("/api/collection/import/apply", response_model=collection_import_api.CollectionApplyOut, tags=["collection"],
              dependencies=[write("before importing a collection")])
    def collection_import_apply(req: collection_import_api.CollectionApplyIn):
        try:
            return collection_import_api.apply(req)
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except collection_sync.AlreadyImported as e:
            raise HTTPException(409, str(e)) from e
        except collection_sync.BelowPledged as e:
            raise HTTPException(409, {"message": str(e), "below_pledged": e.rows}) from e
        except companion_api.CompanionFailure as e:
            raise _companion_failure(e) from e

    @app.get("/api/collection/import/formats", response_model=list[collection_import_api.CollectionFormatOut], tags=["collection"])
    def collection_import_formats():
        return collection_import_api.formats()

    @app.post("/api/collection/import/file/preview", response_model=collection_import_api.CollectionFilePreviewOut, tags=["collection"])
    def collection_import_file_preview(req: collection_import_api.CollectionFileIn):
        try:
            return collection_import_api.preview_file(req)
        except (collection_sync.BadFile, collection_sync.NothingToImport) as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/collection/import/file/apply", response_model=collection_import_api.CollectionApplyOut, tags=["collection"],
              dependencies=[write("before importing a collection")])
    def collection_import_file_apply(req: collection_import_api.CollectionFileApplyIn):
        try:
            return collection_import_api.apply_file(req)
        except (collection_sync.BadFile, collection_sync.NothingToImport) as e:
            raise HTTPException(422, str(e)) from e
        except collection_sync.AlreadyImported as e:
            raise HTTPException(409, str(e)) from e
        except collection_sync.BelowPledged as e:
            raise HTTPException(409, {"message": str(e), "below_pledged": e.rows}) from e

    # ---------- market ----------

    @app.get("/api/market/products", response_model=market_api.FamilyProductsOut, tags=["market"], dependencies=[_live])
    def market_products(code: Annotated[SetCode, Query()]):
        try:
            return market_api.family_products(code)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except mtgjson.MtgJsonError as e:
            raise HTTPException(502, f"Couldn't read MTGJSON: {e}") from e

    @app.get("/api/market/value", response_model=market_api.ProductValueOut, tags=["market"], dependencies=[_live])
    def market_value(set: Annotated[SetCode, Query()], name: Annotated[str, Query(min_length=1)]):
        try:
            return market_api.value_product(set, name)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except (mtgjson.MtgJsonError, scryfall.ScryfallError) as e:
            raise HTTPException(502, f"Couldn't price this product: {e}") from e

    @app.get("/api/market/product-tree", response_model=market_api.TreeNodeOut, tags=["market"], dependencies=[_live])
    def market_product_tree(set: Annotated[SetCode, Query()], name: Annotated[str, Query(min_length=1)]):
        try:
            return market_api.product_tree(set, name)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except (mtgjson.MtgJsonError, scryfall.ScryfallError) as e:
            raise HTTPException(502, f"Couldn't read this product: {e}") from e

    @app.get("/api/market/product-cost", response_model=market_api.ProductCostOut, tags=["market"])
    def market_product_cost(request: Request, kind: Annotated[Literal["sealed", "sld"], Query()], set: Annotated[SetCode, Query()],
                            name: Annotated[str, Query(min_length=1)], finish: Annotated[str | None, Query()] = None):
        # Lists ask for one product per row: only a product valued afresh (not the
        # 30-min memo) counts against the live-read limit.
        try:
            return market_api.product_cost(kind, set, name, finish, on_miss=lambda: security.live_fetch(request))
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except (mtgjson.MtgJsonError, scryfall.ScryfallError) as e:
            raise HTTPException(502, f"Couldn't price this product: {e}") from e

    @app.get("/api/market/secret-lair", response_model=market_api.SldDropsOut, tags=["market"], dependencies=[_live])
    def market_secret_lair(limit: Annotated[int, Query(ge=1, le=200)] = 30):
        try:
            return market_api.sld_drops(limit)
        except RuntimeError as e:  # MtgJsonError: the catalogue couldn't be read
            raise HTTPException(502, f"Couldn't list Secret Lair drops: {e}") from e

    @app.get("/api/market/cards", response_model=market_api.FamilyCardsOut, tags=["market"])
    def market_cards(code: Annotated[SetCode, Query()]):
        try:
            return market_api.family_cards(code)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/market/deck", response_model=market_api.DeckCostOut, tags=["market"])
    def market_deck(request: Request, slug: Annotated[str, Query(min_length=1)], live: bool = False):
        if live:
            security.live_fetch(request)
        try:
            return market_api.deck_cost(slug, live)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except scryfall.ScryfallError as e:
            raise HTTPException(502, f"Scryfall lookup failed: {e}") from e

    # ---------- collection ----------

    @app.get("/api/collection/families", response_model=list[collection_api.FamilyOption], tags=["collection"])
    def collection_families(include: Literal["unowned"] | None = None):
        return collection_api.families(include_unowned=include == "unowned")

    @app.get("/api/collection", response_model=collection_api.CollectionOut, tags=["collection"])
    def collection(families: Annotated[list[str], Query(min_length=1)]):
        return collection_api.family_view(families)

    @app.get("/api/collection/price-trend", response_model=price_trends_api.CollectionTrendOut, tags=["collection"])
    def collection_price_trend(families: Annotated[list[str] | None, Query()] = None,
                               window: price_trends_api.WindowIn = "1y"):
        return price_trends_api.collection(families or [], window)

    @app.post("/api/collection/buy-list", response_model=collection_api.BuyListOut, tags=["collection"])
    def collection_buy_list(body: collection_api.BuyListIn):
        return collection_api.buy_list(body)

    @app.post("/api/collection/checklist/preview", response_model=collection_api.ChecklistPreviewOut, tags=["collection"])
    def collection_checklist_preview(body: collection_api.ChecklistIn):
        try:
            return collection_api.preview_checklist(body)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    # The Edit counts draft: per user, no undo guard (not collection data, like preferences).
    @app.get("/api/collection/checklist/draft", response_model=collection_api.ChecklistDraftOut, tags=["collection"])
    def collection_checklist_draft():
        return collection_api.get_checklist_draft()

    @app.patch("/api/collection/checklist/draft", response_model=collection_api.ChecklistDraftOut, tags=["collection"])
    def collection_checklist_draft_patch(body: collection_api.ChecklistDraftPatchIn):
        try:
            return collection_api.patch_checklist_draft(body)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.delete("/api/collection/checklist/draft", response_model=collection_api.ChecklistDraftOut, tags=["collection"])
    def collection_checklist_draft_clear():
        return collection_api.clear_checklist_draft()

    @app.post("/api/collection/checklist", response_model=collection_api.ChecklistOut, tags=["collection"], dependencies=[write("before saving a checklist")])
    def collection_checklist(body: collection_api.ChecklistIn):
        try:
            return collection_api.save_checklist(body)
        except count_edit.StaleCounts as e:
            # The editor rebases and flags exactly these cells (structured detail).
            raise HTTPException(status_code=409, detail={"message": str(e), "stale": e.rows}) from e
        except count_edit.BelowPledged as e:
            raise HTTPException(status_code=409, detail={"message": str(e), "below": e.rows}) from e
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    # ---------- decks ----------

    @app.get("/api/decks", response_model=list[decks_api.DeckSummaryOut], tags=["decks"])
    def deck_list():
        return decks_api.summaries()

    @app.get("/api/recipes", response_model=decks_api.RecipesOut, tags=["decks"])
    def recipe_list():
        return decks_api.recipe_list()

    @app.get("/api/recipes/{file_name}", response_model=decks_api.RecipeDetailOut, tags=["decks"])
    def recipe_detail(file_name: DeckFileName):
        try:
            return decks_api.recipe_detail(file_name)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except mtgjson.MtgJsonError as e:
            raise HTTPException(status_code=503, detail=f"Couldn't read the MTGJSON deck list: {e}") from e

    @app.get("/api/decks/{slug}", response_model=decks_api.DeckDetailOut, tags=["decks"])
    def deck_detail(slug: str):
        try:
            return decks_api.detail(slug)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    def _deck_call(fn, *args):
        try:
            return fn(*args)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except deck_edit.ReadOnlyDeck as e:
            raise HTTPException(status_code=403, detail=str(e)) from e
        except deck_edit.StaleDraft as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except deck_edit.Shortfall as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.post("/api/decks", response_model=decks_api.ActionOut, status_code=201, tags=["decks"], dependencies=[write("before creating a deck")])
    def deck_create(body: decks_api.NewDeckIn):
        return _deck_call(decks_api.create, body)

    @app.post("/api/decks/import", response_model=decks_api.ImportOut, tags=["decks"], dependencies=[write("before importing a deck")])
    def deck_import(body: decks_api.ImportIn):
        return _deck_call(decks_api.import_deck, body)

    @app.get("/api/decks/{slug}/build-plan", response_model=decks_api.BuildPlanOut, tags=["decks"])
    def deck_build_plan(slug: str):
        return _deck_call(decks_api.build_plan, slug)

    @app.post("/api/decks/{slug}/build", response_model=decks_api.ActionOut, tags=["decks"], dependencies=[write("before building a deck")])
    def deck_build(slug: str, body: decks_api.BuildIn):
        return _deck_call(decks_api.build, slug, body)

    @app.post("/api/decks/{slug}/break-down", response_model=decks_api.ActionOut, tags=["decks"], dependencies=[write("before breaking down a deck")])
    def deck_break_down(slug: str):
        return _deck_call(decks_api.break_down, slug)

    @app.post("/api/decks/{slug}/copy", response_model=decks_api.ActionOut, status_code=201, tags=["decks"], dependencies=[write("before copying a deck")])
    def deck_copy(slug: str, body: decks_api.CopyIn):
        return _deck_call(decks_api.copy, slug, body)

    @app.post("/api/decks/{slug}/preview", response_model=decks_api.PreviewOut, tags=["decks"])
    def deck_preview(slug: str, body: decks_api.PreviewIn):
        return _deck_call(decks_api.preview, slug, body)

    @app.post("/api/decks/{slug}/check", response_model=decks_api.CheckOut, tags=["decks"])
    def deck_check(slug: str, body: decks_api.CheckIn):
        return _deck_call(decks_api.check, slug, body)

    @app.put("/api/decks/{slug}", response_model=decks_api.SaveOut, tags=["decks"], dependencies=[write("before saving a deck")])
    def deck_save(slug: str, body: decks_api.SaveIn):
        return _deck_call(decks_api.save, slug, body)

    @app.get("/api/decks-suggestions", response_model=decks_api.SuggestionsOut, tags=["decks"], dependencies=[_live])
    def deck_suggestions(commander: Annotated[str, Query(min_length=1)]):
        try:
            return decks_api.suggestions(commander)
        except edhrec_engine.EdhrecError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    # ---------- earmarked cards (singles of interest) ----------

    @app.get("/api/earmarks/cards", response_model=list[card_earmarks_api.EarmarkEntryOut], tags=["earmarks"])
    def card_earmarks_list(reason: Literal["collect", "deck"] | None = None,
                           deck: Annotated[str | None, Query(max_length=200)] = None):
        return card_earmarks_api.listing(reason, deck)

    @app.put("/api/earmarks/cards", response_model=card_earmarks_api.CardEarmarkOut, tags=["earmarks"],
             dependencies=[write("before earmarking a card")])
    def card_earmark_save(body: card_earmarks_api.CardEarmarkIn):
        return _deck_call(card_earmarks_api.save, body)

    @app.delete("/api/earmarks/cards/{oracle_id}", response_model=dict[str, bool], tags=["earmarks"],
                dependencies=[write("before removing an earmark")])
    def card_earmark_remove(oracle_id: str):
        return {"removed": card_earmarks_api.remove(oracle_id)}

    @app.post("/api/decks/{slug}/earmarked", response_model=card_earmarks_api.DeckEarmarksOut, tags=["earmarks"])
    def deck_earmarks(slug: str, body: card_earmarks_api.DeckEarmarksIn):
        return _deck_call(card_earmarks_api.for_deck, slug, body)

    # ---------- combos (Commander Spellbook) ----------

    @app.get("/api/decks/{slug}/combos", response_model=combos_api.DeckCombosOut, tags=["combos"], dependencies=[_live])
    def deck_combos(slug: str):
        return _deck_call(combos_api.deck, slug)

    @app.post("/api/combos/draft", response_model=combos_api.DeckCombosOut, tags=["combos"], dependencies=[_live])
    def draft_combos(body: combos_api.DraftCombosIn):
        return combos_api.draft(body)

    @app.get("/api/combos/card", response_model=combos_api.CardCombosOut, tags=["combos"], dependencies=[_live])
    def card_combos(name: Annotated[str, Query(min_length=1, max_length=200)],
                    limit: Annotated[int, Query(ge=1, le=100)] = 30):
        return combos_api.card(name, limit=limit)

    # ---------- art (on-theme printing swaps) ----------

    @app.get("/api/art/tags", response_model=art_api.ArtTagsOut, tags=["art"])
    def art_tags(q: Annotated[str, Query(max_length=100)] = "",
                 limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return art_api.tags(q, limit)

    @app.get("/api/oracle-tags", response_model=oracle_tags_api.OracleTagSearchOut, tags=["oracle-tags"])
    def oracle_tags(q: Annotated[str, Query(max_length=100)] = "",
                    limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return oracle_tags_api.search(q, limit)

    @app.get("/api/oracle-tags/cards", response_model=oracle_tags_api.OracleTagCardsOut, tags=["oracle-tags"])
    def oracle_tag_cards(tags: Annotated[str, Query(max_length=500, description="Comma-separated tag slugs (any of).")] = ""):
        return oracle_tags_api.cards([t for t in tags.split(",") if t.strip()])

    # ---------- card functions (what a card's text does) ----------

    @app.get("/api/card-functions", response_model=card_functions_api.CardFunctionsOut, tags=["card-functions"])
    def card_functions():
        return card_functions_api.catalog()

    @app.get("/api/card-functions/cards", response_model=card_functions_api.FunctionCardsOut, tags=["card-functions"])
    def card_function_cards(ids: Annotated[str, Query(max_length=2000, description="Comma-separated function ids.")] = "",
                            match: card_functions_api.MatchIn = "any"):
        return card_functions_api.cards([i for i in ids.split(",") if i], match)

    @app.get("/api/card-functions/commander", response_model=card_functions_api.CommanderCardsOut, tags=["card-functions"])
    def commander_by_function(name: Annotated[str, Query(min_length=1, max_length=200)],
                              skip: Annotated[str, Query(max_length=2000, description="Comma-separated function ids of the commander to ignore.")] = "",
                              only: Annotated[str, Query(max_length=2000, description="Comma-separated section ids; empty = all.")] = "",
                              own: card_functions_api.OwnIn = "all",
                              q: Annotated[str, Query(max_length=100)] = "",
                              limit: Annotated[int, Query(ge=1, le=300)] = 24):
        try:
            return card_functions_api.for_commander(
                name, [i for i in skip.split(",") if i], [i for i in only.split(",") if i], own, q, limit)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/decks/{slug}/by-function", response_model=card_functions_api.DeckFunctionsOut, tags=["card-functions"])
    def deck_by_function(slug: str, body: card_functions_api.DeckFunctionsIn):
        return _deck_call(card_functions_api.for_deck, slug, body)

    @app.post("/api/art/swaps", response_model=art_api.ArtSwapsOut, tags=["art"])
    def art_swaps(body: art_api.ArtSwapsIn):
        try:
            return art_api.swaps(body)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    # ---------- card surfer ----------

    @app.post("/api/surf/draw", response_model=surf_api.SurfDrawOut, tags=["surf"], dependencies=[_live])
    def surf_draw(body: surf_api.SurfDrawIn):
        """The next random cards for the card surfer (read-only)."""
        try:
            return surf_api.draw(body)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except scryfall.ScryfallError as e:
            raise HTTPException(status_code=502, detail=f"Scryfall didn't answer: {e}") from e

    @app.get("/api/surf/options", response_model=surf_api.SurfOptionsOut, tags=["surf"])
    def surf_options():
        return surf_api.options()

    # ---------- cards ----------

    @app.get("/api/cards/{scryfall_id}/holdings", response_model=cards_api.HoldingsOut, tags=["cards"])
    def card_holdings(scryfall_id: str):
        return cards_api.holdings(scryfall_id)

    @app.get("/api/cards/{scryfall_id}/prices", response_model=price_trends_api.CardPricesOut, tags=["cards"])
    def card_prices(scryfall_id: str, printing: price_trends_api.PrintingIn = "this"):
        try:
            return price_trends_api.card(scryfall_id, printing)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/cards/{scryfall_id}/faces", response_model=cards_api.FacesOut, tags=["cards"])
    def card_faces(scryfall_id: str):
        try:
            return cards_api.faces(scryfall_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    # Fetches the printings the catalog lacks, once per card.
    @app.get("/api/cards/{scryfall_id}/printings", response_model=cards_api.PrintingsOut, tags=["cards"], dependencies=[_live])
    def card_printings(scryfall_id: str):
        try:
            return cards_api.printings(scryfall_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/cards/{scryfall_id}/similar", response_model=card_functions_api.SimilarCardsOut, tags=["cards"])
    def card_similar(scryfall_id: str, owned: bool = False, limit: Annotated[int, Query(ge=1, le=60)] = 6):
        try:
            return card_functions_api.similar(scryfall_id, owned, limit)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/cards/picks", response_model=cards_api.PicksOut, tags=["cards"])
    def card_picks(body: cards_api.PicksIn):
        return cards_api.picks(body)

    @app.post("/api/cards/floors", response_model=cards_api.FloorsOut, tags=["cards"])
    def card_floors(request: Request, body: cards_api.FloorsIn):
        if body.live:
            security.live_fetch(request)
        try:
            return cards_api.floors(body)
        except scryfall.ScryfallError as e:
            raise HTTPException(502, f"Scryfall lookup failed: {e}") from e

    # ---------- history ----------

    @app.get("/api/history", response_model=history_api.HistoryOut, tags=["history"])
    def history_list():
        return history_api.history()

    @app.get("/api/history/{ingest_id}", response_model=history_api.HistoryEventOut, tags=["history"])
    def history_event(ingest_id: int):
        try:
            return history_api.event(ingest_id)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.get("/api/history/{ingest_id}/revert", response_model=history_api.RevertPlanOut, tags=["history"])
    def history_revert_plan(ingest_id: int):
        try:
            return history_api.revert_plan(ingest_id)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.post("/api/history/{ingest_id}/revert", response_model=history_api.RevertOut, tags=["history"],
              dependencies=[write("before reverting an import")])
    def history_revert(ingest_id: int):
        try:
            return history_api.revert(ingest_id)
        except ingest_mod.RevertRefused as e:
            # The dialog re-renders from the fresh plan (structured detail).
            raise HTTPException(status_code=409, detail={
                "message": str(e), "plan": history_api.plan_out(e.plan).model_dump(mode="json"),
            }) from e
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    # ---------- purchases (store orders read by the companion) ----------

    def _purchases(fn):
        try:
            return fn()
        except features_engine.FeatureDisabled as e:
            raise HTTPException(403, str(e)) from e
        except companion_api.CompanionFailure as e:
            raise _companion_failure(e) from e
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except purchases_engine.AlreadyApplied as e:
            raise HTTPException(409, str(e)) from e
        except purchases_engine.PurchaseError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/purchases/stores", response_model=list[purchases_api.StoreOut], tags=["purchases"])
    def purchase_stores():
        return _purchases(purchases_api.stores)

    @app.get("/api/purchases", response_model=purchases_api.PurchasesOut, tags=["purchases"])
    def purchase_list():
        return _purchases(purchases_api.catalog)

    @app.post("/api/purchases/orders", response_model=purchases_api.SaveOut, tags=["purchases"],
              dependencies=[write("before saving store orders")])
    def purchase_save(req: purchases_api.OrdersIn):
        return _purchases(lambda: purchases_api.save(req))

    @app.get("/api/purchases/{purchase_id}", response_model=purchases_api.ReviewOut, tags=["purchases"])
    def purchase_review(purchase_id: int):
        return _purchases(lambda: purchases_api.review(purchase_id))

    @app.post("/api/purchases/{purchase_id}/apply", response_model=purchases_api.ApplyOut, tags=["purchases"],
              dependencies=[write("before adding an order to your collection")])
    def purchase_apply(purchase_id: int):
        return _purchases(lambda: purchases_api.apply(purchase_id))

    @app.delete("/api/purchases/{purchase_id}", status_code=204, tags=["purchases"],
                dependencies=[write("before forgetting an order")])
    def purchase_forget(purchase_id: int):
        _purchases(lambda: purchases_api.forget(purchase_id))

    # ---------- jumpstart ----------

    @app.get("/api/jumpstart/{code}", response_model=jumpstart_api.JumpstartOut, tags=["jumpstart"])
    def jumpstart_view(code: SetCode):
        try:
            return jumpstart_api.view(code)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.post("/api/jumpstart/{code}/buy-list", response_model=jumpstart_api.JumpstartBuyOut, tags=["jumpstart"])
    def jumpstart_buy_list(code: SetCode, body: jumpstart_api.JumpstartBuyIn):
        try:
            return jumpstart_api.buy_list(code, body)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    # ---------- add cards (ingest) ----------

    @app.get("/api/ingest/search", response_model=ingest_api.SearchOut, tags=["ingest"], dependencies=[_live])
    def ingest_search(q: Annotated[str, Query(min_length=2, max_length=120)], limit: Annotated[int, Query(ge=1, le=200)] = 60):
        return ingest_api.search(q, limit)

    @app.post("/api/ingest/resolve", response_model=ingest_api.ResolveOut, tags=["ingest"], dependencies=[_live])
    def ingest_resolve(body: ingest_api.ResolveIn):
        return ingest_api.resolve(body)

    @app.post("/api/ingest/commit", response_model=ingest_api.CommitOut, tags=["ingest"], dependencies=[write("before adding cards")])
    def ingest_commit(body: ingest_api.CommitIn):
        try:
            return ingest_api.commit(body)
        except LookupError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/ingest/precons", response_model=list[ingest_api.PreconOptionOut], tags=["ingest"])
    def ingest_precons(q: str = "", limit: Annotated[int, Query(ge=1, le=200)] = 50):
        return ingest_api.precons(q, limit)

    # ---------- SPA ----------

    if serve_frontend and DIST_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

        index_page: list[str] = []

        @app.get("/{path:path}", include_in_schema=False)
        def spa(request: Request, path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            f = DIST_DIR / path
            if path and f.is_file() and DIST_DIR in f.resolve().parents and f.name != "index.html":
                return FileResponse(f)
            if not hosted:
                return FileResponse(DIST_DIR / "index.html")
            # Hosted: this response's CSP style nonce, in the page and in its policy.
            if not index_page:
                index_page.append((DIST_DIR / "index.html").read_text())
            nonce = security.new_nonce()
            request.state.csp_nonce = nonce
            return HTMLResponse(security.render_index(index_page[0], nonce), headers={"Cache-Control": "no-store"})

    return app

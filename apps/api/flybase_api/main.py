"""Flybase platform API — the FastAPI orchestrator.

Serves ``/api/*`` typed actions and (when built) the static web SPA from the same
process, so the Engaging deployment is one uvicorn behind one tunnel. Stays light:
no scanpy/anndata imports here — the SDK renders Slurm bundles and the stage
bodies run in their own env on the HPC.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import load_settings
from .db import init_db
from .routers import (
    analysis,
    assistant,
    artifacts,
    bags,
    datasets,
    health,
    markers,
    processing_jobs,
    processing_catalog,
    processing_plans,
    references,
    uploads,
    viewer_sessions,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure the schema exists for local/dev runs (prod uses Alembic explicitly).
    init_db()
    from .services.analysis_service import start_monitor
    start_monitor()
    from .services.job_service import start_monitor as start_processing_monitor
    start_processing_monitor()

    # Re-seed the in-memory viewer registry from the database so that sessions
    # previously marked "ready" or "starting" survive server restarts.
    # Without this, _active is None after a restart and /cxg/ returns 503.
    _restore_viewer_registry()

    yield


def _restore_viewer_registry() -> None:
    """Re-populate the in-memory viewer registry from the DB on server startup."""
    import logging
    from sqlmodel import Session, select
    from .db import get_engine
    from .models.db_models import ViewerSession as _VS
    from .services.viewer_service import _registry, ViewerProc, _origin_ready
    from .services.viewer_proxy import set_active_viewer

    log = logging.getLogger(__name__)
    try:
        with Session(get_engine()) as db:
            rows = db.exec(
                select(_VS).where(_VS.status.in_(("ready", "starting")))  # type: ignore[attr-defined]
            ).all()
            for row in rows:
                if not row.internal_url:
                    continue
                origin = row.internal_url.rstrip("/")
                if _origin_ready(origin):
                    # Restore registry entry (pid unknown after restart → None = externally managed)
                    from .models.db_models import Dataset as _DS
                    ds = db.get(_DS, row.dataset_id)
                    if ds and ds.viewer_h5ad_artifact_id:
                        from .services.viewer_service import _resolve_artifact_path

                        h5ad_key = str(_resolve_artifact_path(ds.viewer_h5ad_artifact_id))
                        _registry[h5ad_key] = ViewerProc(
                            origin=origin, port=0, pid=None
                        )
                    # Restore active viewer pointer (last ready session wins)
                    set_active_viewer(row.viewer_session_id, row.project_id, origin)
                    log.info("Restored active viewer session %s → %s", row.viewer_session_id, origin)
                else:
                    # Origin is gone — mark it stopped so the UI can reopen
                    row.status = "stopped"
                    db.add(row)
                    db.commit()
                    log.info("Viewer session %s origin unreachable, marked stopped", row.viewer_session_id)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Viewer registry restore failed: %s", exc)


def create_app() -> FastAPI:
    app = FastAPI(title="Flybase Platform API", version=__version__, lifespan=lifespan)

    app.include_router(health.router)
    app.include_router(analysis.router)
    app.include_router(assistant.router)
    app.include_router(bags.router)
    app.include_router(artifacts.router)
    app.include_router(references.router)
    app.include_router(markers.router)
    app.include_router(uploads.router)
    app.include_router(processing_plans.router)
    app.include_router(processing_catalog.router)
    app.include_router(processing_jobs.router)
    app.include_router(datasets.router)
    app.include_router(viewer_sessions.router)

    # Live-viewer reverse proxy (single-active-session-at-root): cellxgene serves
    # these asset/API paths at ABSOLUTE root, so they are forwarded to the active
    # viewer origin. Registered before the SPA fallback; the platform API never
    # uses /api/v0.2, so there is no collision with /api/health etc.
    from .services import viewer_proxy as vp

    @app.api_route("/api/v0.2/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
                   include_in_schema=False)
    @app.api_route("/cxgapi/v0.2/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
                   include_in_schema=False)
    @app.api_route("/cxg/api/v0.2/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
                   include_in_schema=False)
    async def _cxg_api(path: str, request: Request):
        return await vp.forward_to_origin(request, f"api/v0.2/{path}")

    @app.api_route("/static/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def _cxg_static(path: str, request: Request):
        return await vp.forward_to_origin(request, f"static/{path}")

    @app.api_route("/flybase-ui/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def _cxg_ui(path: str, request: Request):
        return await vp.forward_to_origin(request, f"flybase-ui/{path}")

    # The viewer index, served at ROOT so cellxgene's relative assets (static/…,
    # api/v0.2/…) resolve to /static, /api/v0.2 (base is /) and hit the forwarders
    # above — instead of breaking under a /viewer/{id}/ prefix. Single active
    # viewer; the browser reaches it via the iframe once a session is open.
    @app.api_route("/cxg/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"], include_in_schema=False)
    @app.get("/cxg", include_in_schema=False)
    @app.get("/cxg/", include_in_schema=False)
    async def _cxg_index(request: Request, path: str = ""):
        if vp.active_viewer() is None:
            raise HTTPException(status_code=503, detail="no active viewer session")
        return await vp.forward_to_origin(request, path)

    # Serve the built SPA (apps/web/dist) from the same process, if present.
    # /api and /viewer are already registered (they match first); /assets is a
    # static mount; every other path falls back to index.html so client-side
    # routes (e.g. /processing) work on refresh/deep-link.
    settings = load_settings()
    web_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    if settings.serve_web and web_dist.exists():
        index_html = web_dist / "index.html"
        app.mount("/assets", StaticFiles(directory=str(web_dist / "assets")), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str):
            if full_path.startswith(("api/", "viewer/", "static/", "flybase-ui/", "cxg")):
                raise HTTPException(status_code=404)
            candidate = web_dist / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_html)

    return app


app = create_app()

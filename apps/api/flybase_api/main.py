"""Flybase platform API — the FastAPI orchestrator.

Serves ``/api/*`` typed actions and (when built) the static web SPA from the same
process, so the Engaging deployment is one uvicorn behind one tunnel. Stays light:
no scanpy/anndata imports here — the SDK renders Slurm bundles and the stage
bodies run in their own env on the HPC.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import load_settings
from .db import init_db
from .routers import (
    datasets,
    health,
    markers,
    processing_jobs,
    processing_plans,
    references,
    uploads,
    viewer_sessions,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure the schema exists for local/dev runs (prod uses Alembic explicitly).
    init_db()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="Flybase Platform API", version=__version__, lifespan=lifespan)

    app.include_router(health.router)
    app.include_router(references.router)
    app.include_router(markers.router)
    app.include_router(uploads.router)
    app.include_router(processing_plans.router)
    app.include_router(processing_jobs.router)
    app.include_router(datasets.router)
    app.include_router(viewer_sessions.router)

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
            if full_path.startswith(("api/", "viewer/")):
                raise HTTPException(status_code=404)
            candidate = web_dist / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_html)

    return app


app = create_app()

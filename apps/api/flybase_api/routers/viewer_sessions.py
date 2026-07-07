"""Viewer-session endpoints + the access-checked viewer proxy (§12.10, §18.3).

Launching/reuse goes through the viewer service (never a shell from the request).
The ``/viewer/{session_id}/...`` proxy is FAIL-CLOSED: it resolves the session ->
dataset -> project and runs the same project-access check before forwarding a
single byte, because cellxgene itself has no auth and binds loopback only.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session

from flybase_shared.schemas import ViewerSession as ViewerSessionSchema

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import Dataset, ViewerSession
from ..services import viewer_service

router = APIRouter(tags=["viewer"])


@router.post("/api/datasets/{dataset_id}/viewer-session", response_model=ViewerSessionSchema)
def create_viewer_session(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    try:
        row = viewer_service.open_session(session, ds)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ViewerSessionSchema.model_validate(row.model_dump())


@router.get("/api/viewer-sessions/{viewer_session_id}", response_model=ViewerSessionSchema)
def get_viewer_session(
    viewer_session_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = session.get(ViewerSession, viewer_session_id)
    if not row or row.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail="viewer session not found")
    # Lazy readiness: flip starting->ready when the origin answers, and make it the
    # active viewer (the /cxg proxy streams to whatever is active).
    row = viewer_service.ensure_ready(session, row)
    return ViewerSessionSchema.model_validate(row.model_dump())


@router.post("/api/viewer-sessions/{viewer_session_id}/stop", response_model=ViewerSessionSchema)
def stop_viewer_session(
    viewer_session_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = session.get(ViewerSession, viewer_session_id)
    if not row or row.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail="viewer session not found")
    viewer_service.stop_session(session, row)
    session.refresh(row)
    return ViewerSessionSchema.model_validate(row.model_dump())


@router.api_route("/viewer/{viewer_session_id}/{path:path}",
                  methods=["GET", "POST", "PUT", "OPTIONS"])
async def viewer_proxy(
    viewer_session_id: str,
    path: str,
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Fail-closed reverse proxy to the session's loopback cellxgene origin.

    Verifies project access BEFORE forwarding (the only thing between a private
    dataset and the world; cellxgene has no auth and binds loopback). When a live
    origin is registered for this session, the request is streamed to it (this
    route serves the viewer's index HTML — its absolute sub-resources /static,
    /api/v0.2, /flybase-ui are forwarded by the root routes in main.py). Otherwise
    (dry-run / no live viewer) it returns the auth-check JSON.
    """
    from ..services import viewer_proxy as vp

    row = session.get(ViewerSession, viewer_session_id)
    if not row:
        raise HTTPException(status_code=404, detail="viewer session not found")
    if row.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this viewer session")
    if row.status not in ("starting", "ready"):
        raise HTTPException(status_code=409, detail=f"session is {row.status}")

    av = vp.active_viewer()
    if av and av.viewer_session_id == viewer_session_id:
        # index of the viewer: forward the origin root (or the given subpath)
        return await vp.forward_to_origin(request, path)
    return JSONResponse(
        {"authorized": True, "viewer_session_id": viewer_session_id,
         "origin": row.internal_url, "path": path,
         "note": "no live origin registered for this session"}
    )

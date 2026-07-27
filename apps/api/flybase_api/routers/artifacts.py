"""Project-authorized artifact downloads."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import Artifact

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])

_PREVIEWABLE = {"image/png", "image/jpeg", "image/svg+xml", "application/pdf",
                "application/json", "text/plain", "text/csv"}


@router.get("/{artifact_id}/download")
def download(
    artifact_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = session.get(Artifact, artifact_id)
    if not row or row.project_id != principal.project_id or not row.is_downloadable:
        raise HTTPException(status_code=404, detail="artifact not found")
    path = Path(row.path).resolve()
    if not path.is_file():
        raise HTTPException(status_code=410, detail="artifact file is no longer available")
    return FileResponse(path, filename=path.name)


@router.get("/{artifact_id}/preview")
def preview(
    artifact_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = session.get(Artifact, artifact_id)
    if not row or row.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail="artifact not found")
    path = Path(row.path).resolve()
    if not path.is_file():
        raise HTTPException(status_code=410, detail="artifact file is no longer available")
    media_type = row.mime_type or "application/octet-stream"
    if media_type not in _PREVIEWABLE:
        raise HTTPException(status_code=415, detail="artifact is download-only")
    return FileResponse(path, media_type=media_type,
                        headers={"Content-Security-Policy": "default-src 'none'; img-src 'self' data:"})

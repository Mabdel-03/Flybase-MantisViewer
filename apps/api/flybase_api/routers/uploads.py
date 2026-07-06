"""Upload + intake-inspection endpoints (Build_Plan §12.2, §12.3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from flybase_pipeline_sdk.intake import inspect_upload
from flybase_pipeline_sdk.models import UploadInspection

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.api_models import CreateUploadRequest, CreateUploadResponse
from ..services import upload_service

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


@router.post("", response_model=CreateUploadResponse)
def create_upload(
    req: CreateUploadRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CreateUploadResponse:
    if req.upload_protocol != "local_path_dev":
        raise HTTPException(status_code=400, detail="MVP supports only upload_protocol=local_path_dev")
    if not req.local_path:
        raise HTTPException(status_code=400, detail="local_path is required for local_path_dev")
    try:
        upload = upload_service.register_local_path(
            session, project_id=principal.project_id, user_id=principal.user_id, local_path=req.local_path
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CreateUploadResponse(
        upload_id=upload.upload_id,
        upload_url=f"/api/uploads/{upload.upload_id}",
        protocol=upload.upload_protocol,
        status=upload.status,
    )


@router.post("/{upload_id}/inspect", response_model=UploadInspection)
def inspect(
    upload_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UploadInspection:
    from ..models.db_models import Upload

    upload = session.get(Upload, upload_id)
    if not upload:
        raise HTTPException(status_code=404, detail=f"upload {upload_id} not found")
    if upload.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this upload's project")
    return inspect_upload(upload_service.upload_source_dir(upload))

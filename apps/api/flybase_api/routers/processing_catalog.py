"""Processing module catalog and deployment capability discovery."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from flybase_pipeline_sdk.catalog import catalog_payload
from flybase_pipeline_sdk.intake import inspect_upload

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import DatasetInput, ProcessingPlan, Upload
from ..services.upload_service import upload_source_dir

router = APIRouter(prefix="/api/processing", tags=["processing"])


@router.get("/catalog")
def catalog(
    input_kind: str = Query(default="unknown"),
    plan_id: str | None = Query(default=None),
    upload_id: str | None = Query(default=None),
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    upload = None
    if plan_id:
        plan = session.get(ProcessingPlan, plan_id)
        if not plan or plan.project_id != principal.project_id:
            raise HTTPException(status_code=404, detail=f"plan {plan_id} not found")
        dataset_input = session.get(DatasetInput, plan.dataset_input_id)
        input_kind = dataset_input.input_kind if dataset_input else input_kind
        upload = session.get(Upload, dataset_input.upload_id) if dataset_input else None
    elif upload_id:
        upload = session.get(Upload, upload_id)
        if not upload or upload.project_id != principal.project_id:
            raise HTTPException(status_code=404, detail=f"upload {upload_id} not found")
    metadata_columns: list[str] = []
    if upload:
        inspection = inspect_upload(upload_source_dir(upload))
        input_kind = str(inspection.input_kind)
        for detected in inspection.detected_files:
            if detected.kind_guess == "h5ad":
                metadata_columns.extend(detected.detail.get("obs_keys", []))
    return catalog_payload(input_kind, metadata_columns=metadata_columns)

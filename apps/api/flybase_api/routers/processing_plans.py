"""Processing-plan endpoints (Build_Plan §12.6)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from flybase_pipeline_sdk.planning import PlanBlockedError

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.api_models import CreatePlanRequest
from ..models.db_models import ProcessingPlan, Upload
from ..services import plan_service

router = APIRouter(prefix="/api/processing/plans", tags=["processing"])


@router.post("")
def create_plan(
    req: CreatePlanRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    upload = session.get(Upload, req.upload_id)
    if not upload:
        raise HTTPException(status_code=404, detail=f"upload {req.upload_id} not found")
    if upload.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this upload's project")
    try:
        plan = plan_service.build_and_store_plan(
            session,
            upload=upload,
            project_id=principal.project_id,
            organism=req.organism,
            assay=req.assay,
            reference_id=req.reference_id,
            marker_file_id=req.marker_file_id,
            preset_id=req.preset_id,
            options=req.options,
        )
    except PlanBlockedError as exc:
        raise HTTPException(status_code=422, detail=f"plan blocked: {exc}") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return plan


@router.get("/{plan_id}")
def get_plan(
    plan_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    plan = session.get(ProcessingPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"plan {plan_id} not found")
    if plan.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this plan's project")
    return plan

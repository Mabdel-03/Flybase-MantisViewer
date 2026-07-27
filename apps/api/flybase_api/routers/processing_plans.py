"""Processing-plan endpoints (Build_Plan §12.6)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from flybase_pipeline_sdk.planning import PlanBlockedError
from flybase_shared.schemas import ProcessingSection

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.api_models import CreatePlanRequest, UpdatePlanRequest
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
            experience_mode=req.experience_mode,
            options=req.options,
        )
    except PlanBlockedError as exc:
        raise HTTPException(status_code=422, detail=f"plan blocked: {exc}") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return plan


@router.patch("/{plan_id}")
def update_plan(
    plan_id: str,
    req: UpdatePlanRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    plan = _owned_plan(session, plan_id, principal)
    try:
        return plan_service.update_draft_plan(
            session, plan=plan, revision=req.revision, sections=req.sections,
            input_kind=plan_service.plan_input_kind(session, plan),
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PlanBlockedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{plan_id}/validate")
def validate_plan(
    plan_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    plan = _owned_plan(session, plan_id, principal)
    sections = [ProcessingSection.model_validate(s) for s in plan.sections]
    errors, estimate = plan_service.validate_plan_sections(
        plan, sections, input_kind=plan_service.plan_input_kind(session, plan)
    )
    return {"valid": not errors, "errors": errors, "compute_estimate": estimate}


@router.post("/{plan_id}/finalize")
def finalize_plan(
    plan_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    plan = _owned_plan(session, plan_id, principal)
    try:
        return plan_service.finalize_plan(
            session, plan, input_kind=plan_service.plan_input_kind(session, plan)
        )
    except (ValueError, PlanBlockedError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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


def _owned_plan(session: Session, plan_id: str, principal: Principal) -> ProcessingPlan:
    plan = session.get(ProcessingPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"plan {plan_id} not found")
    if plan.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this plan's project")
    return plan

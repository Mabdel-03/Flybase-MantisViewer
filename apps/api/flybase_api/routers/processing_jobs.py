"""Processing-job endpoints (Build_Plan §12.7)."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlmodel import Session, select

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import JobEvent, ProcessingJob, ProcessingPlan
from ..services import job_service

router = APIRouter(prefix="/api/processing/jobs", tags=["processing"])


@router.post("")
def create_job(
    body: dict,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    plan_id = body.get("processing_plan_id")
    plan = session.get(ProcessingPlan, plan_id) if plan_id else None
    if not plan:
        raise HTTPException(status_code=404, detail=f"plan {plan_id} not found")
    if plan.project_id != principal.project_id:
        raise HTTPException(status_code=403, detail="not authorized for this plan's project")
    # Synchronous for the MVP local path (tiny fixtures finish fast); the real
    # Slurm path returns immediately and a poller advances state.
    job = job_service.create_and_run_job(
        session, plan=plan, project_id=principal.project_id, user_id=principal.user_id,
        run=body.get("run", True),
    )
    return job


@router.get("/{job_id}")
def get_job(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    job = session.get(ProcessingJob, job_id)
    if not job or job.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    return job


@router.get("/{job_id}/events")
def get_job_events(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    job = session.get(ProcessingJob, job_id)
    if not job or job.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    events = session.exec(
        select(JobEvent).where(JobEvent.processing_job_id == job_id).order_by(JobEvent.timestamp)
    ).all()
    return {"job_id": job_id, "events": [e.model_dump() for e in events]}


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    job = session.get(ProcessingJob, job_id)
    if not job or job.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    if job.status in ("succeeded", "failed", "canceled"):
        return job
    job.status = "canceled"
    session.add(job)
    session.commit()
    return job

"""Processing-job endpoints (Build_Plan §12.7)."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlmodel import Session, select

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.api_models import ResolveProcessingDecisionRequest
from ..models.db_models import (
    Artifact,
    JobEvent,
    ProcessingDecision,
    ProcessingJob,
    ProcessingPlan,
    ProcessingSweepCandidate,
    ProcessingTaskRun,
)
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
    if plan.status not in ("ready", "submitted"):
        raise HTTPException(status_code=409, detail="finalize the draft plan before running it")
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


@router.get("/{job_id}/tasks")
def get_job_tasks(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _owned_job(session, job_id, principal)
    tasks = session.exec(select(ProcessingTaskRun).where(
        ProcessingTaskRun.processing_job_id == job_id
    ).order_by(ProcessingTaskRun.created_at)).all()
    candidates = session.exec(select(ProcessingSweepCandidate).where(
        ProcessingSweepCandidate.processing_job_id == job_id
    ).order_by(ProcessingSweepCandidate.created_at)).all()
    return {"tasks": tasks, "candidates": candidates}


@router.get("/{job_id}/artifacts")
def get_job_artifacts(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _owned_job(session, job_id, principal)
    rows = session.exec(select(Artifact).where(
        Artifact.processing_job_id == job_id
    ).order_by(Artifact.created_at)).all()
    return [_artifact_payload(row) for row in rows]


@router.get("/{job_id}/decisions")
def get_job_decisions(
    job_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _owned_job(session, job_id, principal)
    return session.exec(select(ProcessingDecision).where(
        ProcessingDecision.processing_job_id == job_id
    ).order_by(ProcessingDecision.created_at)).all()


@router.post("/{job_id}/decisions/{decision_id}")
def resolve_job_decision(
    job_id: str,
    decision_id: str,
    req: ResolveProcessingDecisionRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _owned_job(session, job_id, principal)
    decision = session.get(ProcessingDecision, decision_id)
    if not decision or decision.processing_job_id != job_id:
        raise HTTPException(status_code=404, detail="decision not found")
    try:
        return job_service.resolve_decision(
            session, decision=decision, option_id=req.option_id,
            use_recommendation=req.use_recommendation, selection_source=req.selection_source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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


def _owned_job(session: Session, job_id: str, principal: Principal) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if not job or job.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    return job


def _artifact_payload(row: Artifact) -> dict:
    return {
        "artifact_id": row.artifact_id, "processing_job_id": row.processing_job_id,
        "section_id": row.section_id, "candidate_id": row.processing_sweep_candidate_id,
        "kind": row.kind, "display_name": row.display_name, "mime_type": row.mime_type,
        "metadata": row.metadata_json, "retention_class": row.retention_class,
        "size_bytes": row.size_bytes, "sha256": row.sha256, "created_at": row.created_at,
        "preview_url": f"/api/artifacts/{row.artifact_id}/preview",
        "download_url": f"/api/artifacts/{row.artifact_id}/download",
    }

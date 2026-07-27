"""Analysis capabilities, preflight, resources, runs, events and results."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlmodel import Session, select

from flybase_analysis_sdk.models import AnalysisRunSpec

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import AnalysisCache, AnalysisEvent, AnalysisRun, Artifact, Dataset
from ..services import analysis_resource_service, analysis_service

router = APIRouter(prefix="/api/analysis", tags=["analysis"])


def _run(session: Session, run_id: str, project_id: str) -> AnalysisRun:
    row = session.get(AnalysisRun, run_id)
    if not row or row.project_id != project_id:
        raise HTTPException(status_code=404, detail=f"analysis run {run_id} not found")
    return row


@router.get("/capabilities")
def get_capabilities():
    return analysis_service.list_capabilities()


@router.get("/resources")
def get_resources(
    organism: str | None = None,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    return analysis_service.list_resources(session, principal.project_id, organism=organism)


@router.post("/resources")
def create_resource(
    name: str = Form(...),
    kind: str = Form(...),
    organism: str = Form(...),
    version: str = Form("custom"),
    gene_id_namespace: str = Form("symbol"),
    metadata_json: str = Form("{}"),
    expected_sha256: str | None = Form(None),
    local_path: str | None = Form(None),
    file: UploadFile | None = File(None),
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    try:
        metadata = json.loads(metadata_json)
        if not isinstance(metadata, dict):
            raise ValueError("metadata_json must contain a JSON object")
        row = analysis_resource_service.create_resource(
            session,
            project_id=principal.project_id,
            name=name,
            kind=kind,
            organism=organism,
            version=version,
            gene_id_namespace=gene_id_namespace,
            upload=file,
            local_path=local_path,
            metadata=metadata,
            expected_sha256=expected_sha256,
        )
        return analysis_service._resource_payload(row, include_path=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/caches")
def get_caches(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    dataset = session.get(Dataset, dataset_id)
    if not dataset or dataset.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    rows = session.exec(
        select(AnalysisCache)
        .where(
            AnalysisCache.project_id == principal.project_id,
            AnalysisCache.dataset_id == dataset_id,
        )
        .order_by(AnalysisCache.created_at.desc())
    ).all()
    return [
        {
            "analysis_cache_id": row.analysis_cache_id,
            "dataset_id": row.dataset_id,
            "source_analysis_run_id": row.source_analysis_run_id,
            "kind": row.kind,
            "created_at": row.created_at,
            "manifest": row.manifest,
        }
        for row in rows
    ]


@router.post("/preflight")
def preflight(
    spec: AnalysisRunSpec,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    try:
        return analysis_service.preflight(session, spec, principal.project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/runs")
def list_runs(
    dataset_id: str | None = None,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    statement = select(AnalysisRun).where(AnalysisRun.project_id == principal.project_id)
    if dataset_id:
        statement = statement.where(AnalysisRun.dataset_id == dataset_id)
    return list(session.exec(statement.order_by(AnalysisRun.created_at.desc())).all())


@router.post("/runs")
def create_run(
    body: dict,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    try:
        spec_body = body.get("spec", body)
        if "spec" not in body:
            spec_body = {k: v for k, v in body.items() if k not in {"run", "smoke"}}
        spec = AnalysisRunSpec.model_validate(spec_body)
        return analysis_service.create_run(
            session,
            spec=spec,
            project_id=principal.project_id,
            user_id=principal.user_id,
            run=body.get("run", True),
            smoke=body.get("smoke", False),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        detail = str(exc)
        try:
            detail = json.loads(detail)
        except json.JSONDecodeError:
            pass
        raise HTTPException(status_code=422, detail=detail) from exc


@router.get("/runs/{run_id}")
def get_run(
    run_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    return _run(session, run_id, principal.project_id)


@router.get("/runs/{run_id}/events")
def get_events(
    run_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _run(session, run_id, principal.project_id)
    events = session.exec(
        select(AnalysisEvent)
        .where(
            AnalysisEvent.analysis_run_id == run_id,
        )
        .order_by(AnalysisEvent.timestamp)
    ).all()
    return {"analysis_run_id": run_id, "events": events}


@router.post("/runs/{run_id}/cancel")
def cancel(
    run_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    return analysis_service.cancel_run(session, _run(session, run_id, principal.project_id))


@router.post("/runs/{run_id}/rerun")
def rerun(
    run_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    original = _run(session, run_id, principal.project_id)
    spec = AnalysisRunSpec.model_validate(original.spec)
    return analysis_service.create_run(
        session,
        spec=spec,
        project_id=principal.project_id,
        user_id=principal.user_id,
        run=True,
    )


@router.get("/runs/{run_id}/results/{view}")
def results(
    run_id: str,
    view: str,
    search: str = "",
    limit: int = Query(250, ge=1, le=500),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = _run(session, run_id, principal.project_id)
    return analysis_service.result_rows(session, row, search=search, limit=limit, offset=offset)


@router.get("/runs/{run_id}/artifacts")
def artifacts(
    run_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _run(session, run_id, principal.project_id)
    rows = session.exec(select(Artifact).where(Artifact.analysis_run_id == run_id)).all()
    return [
        {
            "artifact_id": row.artifact_id,
            "analysis_run_id": row.analysis_run_id,
            "kind": row.kind,
            "display_name": row.display_name,
            "sha256": row.sha256,
            "size_bytes": row.size_bytes,
            "created_at": row.created_at,
            "is_downloadable": row.is_downloadable,
        }
        for row in rows
    ]

"""Job service — state machine, execution, events, dataset registration.

Creates a ProcessingJob from a plan and runs it. The plan body executes as the
SDK ``run-plan`` CLI in the PROCESSING env (the API is light and never imports
scanpy). For the MVP local path this is a synchronous subprocess via
``LocalSubprocessAdapter``; the real-scale path swaps in ``LocalSlurmAdapter``
(pi_lhtsai / mit_preemptable) with the same state machine and preemption-retry.

Every transition writes an append-only JobEvent (§5.9). On success the produced
viewer H5AD is registered as a Dataset (closing the upload -> view loop).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session

from flybase_hpc import LocalSubprocessAdapter, SlurmResources, StageJobSpec
from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..config import load_settings
from ..models.db_models import DatasetInput, JobEvent, ProcessingJob, ProcessingPlan, Upload
from . import dataset_service
from .upload_service import upload_source_dir

# Absolute proc-env python for the heavy run-plan body (the API env lacks scanpy).
_PROC_PY = os.environ.get(
    "FLYBASE_PROC_PYTHON",
    "/orcd/data/lhtsai/001/om2/mabdel03/conda_envs/flybase-proc/bin/python",
)


def _event(session: Session, job_id: str, level: str, message: str, stage: str | None = None) -> None:
    session.add(JobEvent(event_id=new_id("job_event"), processing_job_id=job_id,
                         timestamp=datetime.now(timezone.utc), level=level, stage=stage, message=message))
    session.commit()


def _find_input_h5ad(upload: Upload) -> Path:
    src = upload_source_dir(upload)
    h5ads = list(src.rglob("*.h5ad")) if src.is_dir() else [src]
    if not h5ads:
        raise FileNotFoundError(f"no h5ad in upload {upload.upload_id}")
    return h5ads[0]


def _find_marker(upload: Upload) -> str | None:
    src = upload_source_dir(upload)
    for pat in ("*.tsv", "*.csv"):
        for f in src.rglob(pat):
            head = f.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:1]
            if head and "cell_type" in head[0].lower():
                return str(f)
    return None


def create_and_run_job(
    session: Session, *, plan: ProcessingPlan, project_id: str, user_id: str,
    adapter=None, run: bool = True,
) -> ProcessingJob:
    """Create a job for a plan and (optionally) execute it synchronously."""
    settings = load_settings()
    job = ProcessingJob(
        processing_job_id=new_id("processing_job"),
        processing_plan_id=plan.processing_plan_id,
        project_id=project_id,
        status="queued",
        submitted_by=user_id,
        created_at=datetime.now(timezone.utc),
    )
    session.add(job)
    session.commit()
    _event(session, job.processing_job_id, "info", "job created")
    if not run:
        session.refresh(job)
        return job

    di = session.get(DatasetInput, plan.dataset_input_id)
    upload = session.get(Upload, di.upload_id) if di else None
    if not upload:
        return _fail(session, job, "plan has no resolvable upload")

    try:
        input_h5ad = _find_input_h5ad(upload)
        marker = _find_marker(upload)
    except FileNotFoundError as exc:
        return _fail(session, job, str(exc))

    run_dir = data_root() / "runs" / project_id / job.processing_job_id
    run_dir.mkdir(parents=True, exist_ok=True)
    plan_json = run_dir / "plan.json"
    plan_payload = plan.model_dump(mode="json")
    plan_payload["processing_job_id"] = job.processing_job_id
    plan_json.write_text(json.dumps(plan_payload), encoding="utf-8")

    cmd = [
        _PROC_PY, "-m", "flybase_pipeline_sdk.cli", "run-plan",
        "--plan", str(plan_json), "--input", str(input_h5ad),
        "--out-dir", str(run_dir / "outputs"), "--config-root", str(settings.config_dir),
    ]
    if marker:
        cmd += ["--marker-file", marker]

    job.status = "running"
    job.started_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    _event(session, job.processing_job_id, "info", f"running plan ({len([s for s in plan.stages if s.get('enabled')])} stages)")

    adapter = adapter or LocalSubprocessAdapter()
    log_path = str(run_dir / "run_%j.log")
    spec = StageJobSpec(
        name="run_plan", command=cmd,
        resources=SlurmResources(partition="mit_normal", cpus=8, mem_gb=64, time_minutes=480),
        log_path=log_path, env={"FLYBASE_CONFIG_DIR": str(settings.config_dir)},
    )
    submitted = adapter.submit(spec, work_dir=run_dir)
    st = adapter.status(submitted)
    if st.state.value != "succeeded":
        tail = adapter.tail_log(submitted, 40)
        return _fail(session, job, f"run-plan failed ({st.raw}); log tail:\n{tail}")

    # Register the produced dataset (closes the loop).
    result_path = run_dir / "outputs" / "result.json"
    if not result_path.exists():
        return _fail(session, job, "run-plan produced no result.json")
    result = json.loads(result_path.read_text())
    if not (result.get("analysis_contract_ok") and result.get("viewer_contract_ok")):
        return _fail(session, job, f"output contracts failed: {result.get('contract_errors')}")

    ds = dataset_service.register_dataset(
        session, project_id=project_id, name=f"Dataset from {job.processing_job_id[:12]}",
        organism=str(plan.organism), assay=str(plan.assay),
        viewer_h5ad_path=result["viewer_h5ad"], analysis_h5ad_path=result["analysis_h5ad"],
        sidecar_dir=result.get("sidecar_dir"), default_color=result.get("default_color"),
        n_obs=result.get("n_obs", 0), n_vars=result.get("n_vars", 0),
        obs_columns=result.get("obs_columns", []), source_processing_job_id=job.processing_job_id,
    )
    job.status = "succeeded"
    job.finished_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    _event(session, job.processing_job_id, "info", f"succeeded; registered dataset {ds.dataset_id}")
    session.refresh(job)
    return job


def _fail(session: Session, job: ProcessingJob, summary: str) -> ProcessingJob:
    job.status = "failed"
    job.failure_summary = summary
    job.finished_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    _event(session, job.processing_job_id, "error", summary)
    session.refresh(job)
    return job

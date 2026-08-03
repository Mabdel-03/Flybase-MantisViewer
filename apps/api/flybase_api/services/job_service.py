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
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import product
from pathlib import Path

from sqlmodel import Session, select

from flybase_pipeline_sdk.catalog import method_for, tool_capabilities
from flybase_pipeline_sdk.external import (
    cellbender_expected_outputs,
    cellranger_expected_outputs,
    render_cellbender,
    render_cellranger_count,
)
from flybase_pipeline_sdk.selectors import (
    DeterministicRuleSelector,
    catalog_default_option,
    score_candidate,
)
from flybase_shared.schemas import ProcessingSection

from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..config import load_settings
from ..models.db_models import (
    Artifact,
    Dataset,
    DatasetInput,
    JobEvent,
    ProcessingDecision,
    ProcessingJob,
    ProcessingPlan,
    ProcessingSweepCandidate,
    ProcessingTaskRun,
    ReferenceGenome,
    Upload,
)
from . import dataset_service
from .upload_service import upload_source_dir

# Absolute proc-env python for the heavy processing body (the API env lacks scanpy).
# Prefer FLYBASE_PROC_PYTHON; relative paths are resolved against the
# project root (deduced from __file__) so that `.venv\Scripts\python.exe`
# always means the root venv, never the nested `apps/api/.venv`.
# If nothing is configured, fall back to sys.executable (the Python that is
# running this API process).
import sys as _sys

_DEFAULT_PROC_PY = getattr(_sys, "executable", None) or "python"

# Project root: apps/api/flybase_api/services/job_service.py -> parents[4]
_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_modular_monitor_started = False
_modular_monitor_lock = threading.Lock()
_modular_job_locks: dict[str, threading.Lock] = {}
_modular_job_locks_guard = threading.Lock()


def _event(session: Session, job_id: str, level: str, message: str,
           stage: str | None = None, payload: dict | None = None) -> None:
    session.add(JobEvent(event_id=new_id("job_event"), processing_job_id=job_id,
                         timestamp=datetime.now(timezone.utc), level=level, stage=stage,
                         message=message, payload=payload or {}))
    session.commit()


def _find_input_h5ad(upload: Upload) -> Path:
    src = upload_source_dir(upload)
    h5ads = list(src.rglob("*.h5ad")) if src.is_dir() else [src]
    if not h5ads:
        raise FileNotFoundError(f"no h5ad in upload {upload.upload_id}")
    return h5ads[0]


def _initial_checkpoint(upload: Upload) -> Path:
    """Return H5AD, a 10x H5, or the FASTQ bundle root for the first section."""
    source = upload_source_dir(upload)
    h5ads = list(source.rglob("*.h5ad")) if source.is_dir() else (
        [source] if source.suffix.lower() == ".h5ad" else []
    )
    if h5ads:
        return h5ads[0]
    h5s = list(source.rglob("*.h5")) if source.is_dir() else (
        [source] if source.suffix.lower() == ".h5" else []
    )
    return h5s[0] if h5s else source


def _fastq_sample_ids(source: Path) -> list[str]:
    """Infer stable 10x sample prefixes without accepting free-form shell input."""
    fastqs = [path for path in source.rglob("*") if path.is_file()
              and path.name.lower().endswith((".fastq.gz", ".fq.gz", ".fastq", ".fq"))]
    samples: set[str] = set()
    for path in fastqs:
        match = re.match(r"(.+?)(?:_S\d+)?_L\d{3}_[RI][12]_\d{3}", path.name)
        samples.add(match.group(1) if match else path.name.split("_R", 1)[0])
    return sorted(value for value in samples if re.fullmatch(r"[A-Za-z0-9_.-]+", value))


def _find_marker(upload: Upload) -> str | None:
    src = upload_source_dir(upload)
    for pat in ("*.tsv", "*.csv"):
        for f in src.rglob(pat):
            head = f.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:1]
            if head and "cell_type" in head[0].lower():
                return str(f)
    return None


def _proc_python() -> str:
    raw = os.environ.get("FLYBASE_PROC_PYTHON")
    if raw and raw.strip():
        path = Path(raw.strip())
        if not path.is_absolute():
            # Resolve relative paths against the project root so that
            # `.venv\Scripts\python.exe` always points to the repo root
            # venv, never to a nested `apps/api/.venv`.
            path = _PROJECT_ROOT / path
        resolved = str(path.resolve())
        if Path(resolved).exists():
            return resolved
    # Fall back to sys.executable (the Python running this API process),
    # which is the root venv and always has the SDK installed.
    return _DEFAULT_PROC_PY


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

    if plan.sections:
        if plan.status not in ("ready", "submitted"):
            return _fail(session, job, "processing plan must be finalized before it can run")
        plan.status = "submitted"
        session.add(plan); session.commit()
        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.execution_backend = os.environ.get("FLYBASE_PROCESSING_EXECUTION", "local")
        session.add(job); session.commit()
        if os.environ.get("FLYBASE_JOBS_SYNC"):
            _execute_modular_job(job.processing_job_id)
        else:
            threading.Thread(target=_execute_modular_job, args=(job.processing_job_id,),
                             daemon=True, name=f"processing-{job.processing_job_id[:12]}").start()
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
        _proc_python(), "-m", "flybase_pipeline_sdk.cli", "run-plan",
        "--plan", str(plan_json), "--input", str(input_h5ad),
        "--out-dir", str(run_dir / "outputs"), "--config-root", str(settings.config_dir),
    ]
    if marker:
        cmd += ["--marker-file", marker]

    job.status = "running"
    job.started_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    n_stages = len([s for s in plan.stages if s.get("enabled")])
    _event(session, job.processing_job_id, "info", f"running plan ({n_stages} stages)")

    ctx = _ExecCtx(
        job_id=job.processing_job_id, project_id=project_id, cmd=cmd, run_dir=run_dir,
        organism=str(plan.organism), assay=str(plan.assay),
        config_dir=str(settings.config_dir),
    )
    # Synchronous for tests; background thread (live progress) in production.
    if os.environ.get("FLYBASE_JOBS_SYNC"):
        _execute_job(ctx)
    else:
        threading.Thread(target=_execute_job, args=(ctx,), daemon=True).start()
    session.refresh(job)
    return job


def _choice_grid(section: ProcessingSection) -> list[dict]:
    keys: list[str] = []
    values: list[list] = []
    for key, choice in section.parameters.items():
        keys.append(key)
        values.append(list(choice.values) if choice.mode == "sweep" else [choice.value])
    return [dict(zip(keys, combo, strict=True)) for combo in product(*values)] if keys else [{}]


def _selected_candidate(session: Session, job_id: str, section_id: str) -> ProcessingSweepCandidate | None:
    return session.exec(
        select(ProcessingSweepCandidate).where(
            ProcessingSweepCandidate.processing_job_id == job_id,
            ProcessingSweepCandidate.section_id == section_id,
            ProcessingSweepCandidate.status == "selected",
        )
    ).first()


def _execute_modular_job(job_id: str) -> None:
    """Serialize reconciliation per job inside an API worker."""
    with _modular_job_locks_guard:
        lock = _modular_job_locks.setdefault(job_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return
    try:
        _reconcile_modular_job(job_id)
    finally:
        lock.release()


def _reconcile_modular_job(job_id: str) -> None:
    """Idempotently advance a modular job until it pauses or finishes."""
    from ..db import get_engine

    with Session(get_engine()) as session:
        job = session.get(ProcessingJob, job_id)
        if not job or job.status in {"canceled", "succeeded"}:
            return
        plan = session.get(ProcessingPlan, job.processing_plan_id)
        di = session.get(DatasetInput, plan.dataset_input_id) if plan else None
        upload = session.get(Upload, di.upload_id) if di else None
        if not plan or not upload:
            _fail(session, job, "plan has no resolvable upload")
            return
        checkpoint = _initial_checkpoint(upload)
        marker = _find_marker(upload)
        sections = [ProcessingSection.model_validate(s) for s in plan.sections]

        for section in sections:
            session.refresh(job)
            if job.status == "canceled":
                return
            if not section.enabled or section.method_id == "skip":
                continue
            selected = _selected_candidate(session, job_id, section.section_id)
            if selected and selected.output_artifact_id:
                artifact = session.get(Artifact, selected.output_artifact_id)
                if artifact and Path(artifact.path).exists():
                    checkpoint = Path(artifact.path)
                    if section.section_id == "finalization":
                        _finalize_modular_job(job, plan, upload, checkpoint, marker)
                        return
                    continue
            pending = session.exec(
                select(ProcessingDecision).where(
                    ProcessingDecision.processing_job_id == job_id,
                    ProcessingDecision.section_id == section.section_id,
                    ProcessingDecision.status == "pending",
                )
            ).first()
            if pending:
                job.status = "waiting_for_decision"
                job.awaiting_decision_id = pending.processing_decision_id
                session.add(job); session.commit()
                return

            job.status = "running"
            job.current_section_id = section.section_id
            job.current_stage = method_for(section).stage_names[0] if method_for(section).stage_names else section.section_id
            session.add(job); session.commit()
            _event(session, job_id, "info", f"Running {section.title}", stage=section.section_id)

            if section.section_id == "finalization":
                final_candidate = _run_section_candidate(session, job, plan, upload, section,
                                                         checkpoint, {}, marker, 0)
                final_candidate.status = "selected"
                session.add(final_candidate); session.commit()
                _finalize_modular_job(job, plan, upload, Path(session.get(Artifact, final_candidate.output_artifact_id).path), marker)
                return

            existing = session.exec(
                select(ProcessingSweepCandidate).where(
                    ProcessingSweepCandidate.processing_job_id == job_id,
                    ProcessingSweepCandidate.section_id == section.section_id,
                )
            ).all()
            candidates = [candidate for candidate in existing if candidate.status in {"succeeded", "selected"}]
            successful_by_parameters = {
                json.dumps(candidate.parameters, sort_keys=True): candidate for candidate in candidates
            }
            for index, params in enumerate(_choice_grid(section)):
                parameter_key = json.dumps(params, sort_keys=True)
                if parameter_key not in successful_by_parameters:
                    try:
                        completed_candidate = _run_section_candidate(
                            session, job, plan, upload, section, checkpoint, params, marker, index
                        )
                        candidates.append(completed_candidate)
                        successful_by_parameters[parameter_key] = completed_candidate
                    except Exception as exc:  # noqa: BLE001
                        _fail(session, job, f"{section.title} failed: {exc}")
                        return

            payloads = [{"candidate_id": c.processing_sweep_candidate_id, "status": c.status,
                         "score": c.score, "score_breakdown": c.score_breakdown,
                         "reason": c.recommendation_reason} for c in candidates]
            recommendation = DeterministicRuleSelector().select(section.section_id, payloads)
            chosen = next(c for c in candidates if c.processing_sweep_candidate_id == recommendation.option_id)
            minimum_confidence = float(os.environ.get("FLYBASE_RECOMMENDATION_MIN_CONFIDENCE", "0.05"))
            used_catalog_default = False
            if (str(plan.experience_mode) == "automatic"
                    and recommendation.confidence < minimum_confidence):
                chosen = catalog_default_option(section, candidates)
                used_catalog_default = True
            must_pause = str(section.approval_policy) == "pause" and str(plan.experience_mode) != "automatic"
            if must_pause:
                decision = ProcessingDecision(
                    processing_decision_id=new_id("processing_decision"), processing_job_id=job_id,
                    section_id=section.section_id,
                    kind="sweep_selection" if len(candidates) > 1 else "section_approval",
                    status="pending", prompt=f"Review {section.title} diagnostics and choose the checkpoint to continue.",
                    options=[{"option_id": c.processing_sweep_candidate_id, "label": f"Candidate {i + 1}",
                              "parameters": c.parameters, "score": c.score,
                              "output_artifact_id": c.output_artifact_id}
                             for i, c in enumerate(candidates)],
                    recommended_option_id=recommendation.option_id,
                    recommendation={"selector": recommendation.selector, "score": recommendation.score,
                                    "confidence": recommendation.confidence, "reason": recommendation.reason,
                                    "score_breakdown": recommendation.score_breakdown},
                )
                session.add(decision)
                job.status = "waiting_for_decision"
                job.awaiting_decision_id = decision.processing_decision_id
                session.add(job); session.commit()
                _event(session, job_id, "info", f"Waiting for approval after {section.title}",
                       stage=section.section_id, payload={"decision_id": decision.processing_decision_id})
                return
            chosen.status = "selected"
            session.add(chosen); session.commit()
            _event(
                session, job_id, "info",
                (f"Selected catalog default for {section.title} because rule confidence "
                 f"was {recommendation.confidence:.2f}"
                 if used_catalog_default else f"Selected Flybase recommendation for {section.title}"),
                stage=section.section_id,
                payload={"candidate_id": chosen.processing_sweep_candidate_id,
                         "selection_source": "catalog_default" if used_catalog_default else "rules"},
            )
            checkpoint = Path(session.get(Artifact, chosen.output_artifact_id).path)


def _run_section_candidate(session: Session, job: ProcessingJob, plan: ProcessingPlan,
                           upload: Upload, section: ProcessingSection, input_h5ad: Path,
                           params: dict, marker: str | None, index: int) -> ProcessingSweepCandidate:
    run_root = data_root() / "runs" / job.project_id / job.processing_job_id
    candidate = ProcessingSweepCandidate(
        processing_sweep_candidate_id=new_id("processing_sweep_candidate"),
        processing_job_id=job.processing_job_id, section_id=section.section_id,
        parameters=params, status="running",
    )
    session.add(candidate); session.commit()
    candidate_dir = run_root / "sections" / f"{section.section_id}" / f"candidate_{index + 1:02d}"
    artifacts_dir = candidate_dir / "artifacts"
    candidate_dir.mkdir(parents=True, exist_ok=True)
    log_path = candidate_dir / "run.log"
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        task = ProcessingTaskRun(
            processing_task_run_id=new_id("processing_task_run"),
            processing_job_id=job.processing_job_id, section_id=section.section_id,
            stage_name=section.section_id, candidate_id=candidate.processing_sweep_candidate_id,
            attempt=attempt, status="running", parameters=params,
            started_at=datetime.now(timezone.utc),
        )
        session.add(task); session.commit()
        try:
            result, output_checkpoint, checkpoint_kind = _execute_candidate_body(
                session=session, job=job, plan=plan, upload=upload, section=section,
                input_checkpoint=input_h5ad, params=params, marker=marker,
                candidate=candidate, candidate_dir=candidate_dir,
                artifacts_dir=artifacts_dir, log_path=log_path,
            )
            if not output_checkpoint.exists():
                raise FileNotFoundError(f"section produced no checkpoint at {output_checkpoint}")
        except Exception as exc:
            task.status = "failed"; task.failure_summary = str(exc)
            task.finished_at = datetime.now(timezone.utc)
            session.add(task); session.commit()
            retryable = _is_retryable_failure(log_path, exc)
            if retryable and attempt < max_attempts:
                _event(
                    session, job.processing_job_id, "warning",
                    f"{section.title} attempt {attempt} was preempted/node-failed; retrying",
                    stage=section.section_id,
                )
                continue
            candidate.status = "failed"
            session.add(candidate); session.commit()
            raise

        manifest_path = artifacts_dir / "candidate_manifest.json"
        manifest_path.write_text(json.dumps({
            "manifest_version": "flybase_processing_candidate_v1",
            "processing_job_id": job.processing_job_id,
            "processing_plan_id": plan.processing_plan_id,
            "catalog_version": plan.catalog_version,
            "pipeline_sdk_version": plan.pipeline_sdk_version,
            "section_id": section.section_id,
            "method_id": section.method_id,
            "candidate_id": candidate.processing_sweep_candidate_id,
            "attempt": attempt,
            "parameters": params,
            "input_checkpoint": str(input_h5ad),
            "output_checkpoint": str(output_checkpoint),
            "tool_capabilities": [item.model_dump(mode="json") for item in tool_capabilities()],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }, indent=2, sort_keys=True), encoding="utf-8")
        result.setdefault("artifacts", []).append({
            "kind": "manifest", "display_name": f"{section.title} manifest",
            "path": str(manifest_path), "mime_type": "application/json",
        })

        output_artifact = _register_artifact(
            session, job=job, path=output_checkpoint, kind=checkpoint_kind,
            display_name=f"{section.title} · candidate {index + 1}", section_id=section.section_id,
            task_id=task.processing_task_run_id, candidate_id=candidate.processing_sweep_candidate_id,
            mime_type="application/x-hdf5" if output_checkpoint.is_file() else "application/x-directory",
            retention_class="candidate_checkpoint", metadata={"parameters": params},
        )
        for item in result.get("artifacts", []):
            item_path = Path(item["path"])
            if not item_path.exists():
                continue
            _register_artifact(
                session, job=job, path=item_path, kind=item["kind"],
                display_name=item["display_name"], section_id=section.section_id,
                task_id=task.processing_task_run_id,
                candidate_id=candidate.processing_sweep_candidate_id,
                mime_type=item.get("mime_type"), metadata={"parameters": params},
            )
        if log_path.exists():
            _register_artifact(
                session, job=job, path=log_path, kind="log",
                display_name=f"{section.title} log", section_id=section.section_id,
                task_id=task.processing_task_run_id,
                candidate_id=candidate.processing_sweep_candidate_id,
                mime_type="text/plain",
            )
        score, breakdown, reason = score_candidate(
            section.section_id, result.get("metrics", {}), index
        )
        candidate.status = "succeeded"; candidate.score = score
        candidate.score_breakdown = breakdown; candidate.recommendation_reason = reason
        candidate.output_artifact_id = output_artifact.artifact_id
        task.status = "succeeded"; task.metrics = result.get("metrics", {})
        task.output_artifact_id = output_artifact.artifact_id
        task.finished_at = datetime.now(timezone.utc)
        session.add(candidate); session.add(task); session.commit(); session.refresh(candidate)
        return candidate
    raise RuntimeError(f"{section.title} exhausted retries")


def _execute_candidate_body(*, session: Session, job: ProcessingJob, plan: ProcessingPlan,
                            upload: Upload, section: ProcessingSection,
                            input_checkpoint: Path, params: dict, marker: str | None,
                            candidate: ProcessingSweepCandidate, candidate_dir: Path,
                            artifacts_dir: Path, log_path: Path) -> tuple[dict, Path, str]:
    """Execute a catalog runner and return its evidence plus immutable checkpoint."""
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    if section.module_id == "input_validation":
        if input_checkpoint.suffix.lower() != ".h5ad":
            # Non-h5ad checkpoint (10x directory, FASTQ bundle) — just check file exists.
            summary = artifacts_dir / "input_summary.json"
            summary.write_text(json.dumps({
                "source": str(input_checkpoint), "exists": input_checkpoint.exists(),
                "fastq_samples": _fastq_sample_ids(upload_source_dir(upload)),
            }, indent=2), encoding="utf-8")
            return ({"metrics": {"contract_ok": input_checkpoint.exists()}, "artifacts": [{
                "kind": "report_json", "display_name": "Input summary",
                "path": str(summary), "mime_type": "application/json",
            }]}, input_checkpoint, "checkpoint_input")
        # h5ad input: run validate_input in-process — no CLI subprocess needed.
        try:
            import anndata as ad
            from flybase_pipeline_sdk.stages.base import StageConfig
            from flybase_pipeline_sdk.stages.validate_input import validate_input
            from flybase_pipeline_sdk.presets import resolve_preset

            preset = resolve_preset(plan.preset_id, root=load_settings().config_dir)
            adata = ad.read_h5ad(input_checkpoint)
            n_obs_before = int(adata.n_obs)
            adata = validate_input(
                adata,
                StageConfig(stage="validate_input", preset=preset, params={},
                            artifacts_dir=str(artifacts_dir)),
            )
            output_h5ad = candidate_dir / "checkpoint.h5ad"
            output_h5ad.parent.mkdir(parents=True, exist_ok=True)
            adata.write_h5ad(output_h5ad)
            from flybase_pipeline_sdk.diagnostics import generate_section_diagnostics
            artifacts, metrics = generate_section_diagnostics(
                "input_validation", adata, str(artifacts_dir), n_before=n_obs_before
            )
            metrics["contract_ok"] = bool(adata.n_obs and adata.n_vars)
            metrics.setdefault("validation_problems",
                               adata.uns.get("flybase_intake", {}).get("validation_problems", []))
            result = {"output_h5ad": str(output_h5ad), "artifacts": artifacts, "metrics": metrics}
            result_path = artifacts_dir / "section_result.json"
            result_path.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
            return result, output_h5ad, "checkpoint_h5ad"
        except Exception as exc:
            raise RuntimeError(f"input validation failed: {exc}") from exc
    if section.module_id == "quantification":
        checkpoint, artifacts = _run_cellranger_candidate(
            session, job, plan, upload, params, candidate_dir, log_path
        )
        result = _diagnose_10x("quantification", checkpoint, artifacts_dir, log_path)
        result["artifacts"] = artifacts + result.get("artifacts", [])
        return result, checkpoint, "checkpoint_10x_directory"
    if section.module_id == "ambient_rna":
        checkpoint, artifacts = _run_cellbender_candidate(
            session, job, input_checkpoint, params, candidate, candidate_dir, log_path
        )
        result = _diagnose_10x(
            "ambient_rna", checkpoint, artifacts_dir, log_path,
            before=input_checkpoint,
        )
        result["artifacts"] = artifacts + result.get("artifacts", [])
        return result, checkpoint, "checkpoint_10x_directory"

    output_h5ad = candidate_dir / "checkpoint.h5ad"
    run_params = dict(params)
    if marker:
        run_params["marker_file"] = marker
    command = [_proc_python(), "-m", "flybase_pipeline_sdk.cli"]
    if section.module_id == "conversion" and input_checkpoint.suffix.lower() != ".h5ad":
        command += ["convert-10x", "--input", str(input_checkpoint),
                    "--output", str(output_h5ad), "--artifacts-dir", str(artifacts_dir)]
    else:
        command += ["run-section", "--section", section.module_id,
                    "--method", section.method_id, "--preset", plan.preset_id,
                    "--input", str(input_checkpoint), "--output", str(output_h5ad),
                    "--artifacts-dir", str(artifacts_dir),
                    "--params-json", json.dumps(run_params),
                    "--config-root", str(load_settings().config_dir)]
    completed = _run_logged(command, log_path)
    if completed.returncode != 0:
        tail = ""
        if log_path.exists():
            try:
                lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                tail = "\n".join(lines[-20:]) if lines else "(empty log)"
            except OSError:
                tail = "(could not read log)"
        raise RuntimeError(
            f"section command exited {completed.returncode}"
            + (f"; log tail:\n{tail}" if tail else "")
        )
    result_path = artifacts_dir / "section_result.json"
    if not result_path.exists():
        raise RuntimeError("section produced no section_result.json")
    return json.loads(result_path.read_text()), output_h5ad, "checkpoint_h5ad"


def _run_logged(command: list[str], log_path: Path, *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"$ {json.dumps(command)}\n")
        return subprocess.run(
            command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "HDF5_USE_FILE_LOCKING": "FALSE"},
        )


def _is_retryable_failure(log_path: Path, exc: Exception) -> bool:
    text = str(exc)
    if log_path.exists():
        text += "\n" + log_path.read_text(encoding="utf-8", errors="ignore")[-8000:]
    return bool(re.search(r"PREEMPT|NODE_FAIL|node failure|slurmstepd.*CANCELLED", text, re.I))


def _run_cellranger_candidate(session: Session, job: ProcessingJob, plan: ProcessingPlan,
                              upload: Upload, params: dict, candidate_dir: Path,
                              log_path: Path) -> tuple[Path, list[dict]]:
    reference = session.get(ReferenceGenome, plan.reference_id) if plan.reference_id else None
    if not reference or not reference.cellranger_compatible or not reference.path_on_hpc:
        raise ValueError("Cell Ranger requires an explicit compatible reference")
    source = upload_source_dir(upload)
    samples = _fastq_sample_ids(source)
    if not samples:
        raise ValueError("no supported GEX FASTQ sample names were detected")
    output_root = candidate_dir / "cellranger_outputs"
    artifacts: list[dict] = []
    for sample_id in samples:
        sample_root = output_root / sample_id
        run_id = re.sub(r"[^A-Za-z0-9_-]", "_", f"{sample_id}_{job.processing_job_id[-8:]}")
        command = render_cellranger_count(
            run_id=run_id, fastq_dir=str(source), reference_dir=reference.path_on_hpc,
            output_root=str(sample_root), params=params,
            cpus=int(os.environ.get("FLYBASE_CELLRANGER_CPUS", "8")),
            mem_gb=int(os.environ.get("FLYBASE_CELLRANGER_MEM_GB", "64")),
            sample_id=sample_id,
        )
        completed = _run_logged(command, log_path, cwd=candidate_dir)
        if completed.returncode != 0:
            raise RuntimeError(f"Cell Ranger exited {completed.returncode} for {sample_id}")
        for key, path_value in cellranger_expected_outputs(str(sample_root)).items():
            path = Path(path_value)
            if path.exists():
                artifacts.append({
                    "kind": "report_html" if key == "web_summary" else
                            "metrics_csv" if key == "metrics" else "matrix_h5",
                    "display_name": f"{sample_id} · {key.replace('_', ' ').title()}",
                    "path": str(path),
                    "mime_type": "text/html" if key == "web_summary" else
                                 "text/csv" if key == "metrics" else "application/x-hdf5",
                })
    return output_root, artifacts


def _run_cellbender_candidate(session: Session, job: ProcessingJob, input_checkpoint: Path,
                              params: dict, candidate: ProcessingSweepCandidate,
                              candidate_dir: Path, log_path: Path) -> tuple[Path, list[dict]]:
    if input_checkpoint.is_dir():
        matrices = sorted(input_checkpoint.rglob("raw_feature_bc_matrix.h5"))
        matrices = matrices or sorted(input_checkpoint.rglob("filtered_feature_bc_matrix.h5"))
    else:
        matrices = [input_checkpoint]
    if not matrices:
        raise ValueError("CellBender requires a raw 10x H5 matrix")
    output_root = candidate_dir / "cellbender_outputs"
    artifacts: list[dict] = []
    reusable = _cellbender_reusable_checkpoint(session, job.processing_job_id, params)
    for index, matrix in enumerate(matrices, 1):
        sample_id = matrix.parent.parent.name or f"sample_{index}"
        sample_root = output_root / sample_id
        sample_root.mkdir(parents=True, exist_ok=True)
        output_h5 = sample_root / "corrected.h5"
        command = render_cellbender(
            input_h5=str(matrix), output_h5=str(output_h5), params=params,
            checkpoint=str(reusable) if reusable else None,
        )
        completed = _run_logged(command, log_path, cwd=sample_root)
        if completed.returncode != 0:
            raise RuntimeError(f"CellBender exited {completed.returncode} for {sample_id}")
        for key, path_value in cellbender_expected_outputs(str(output_h5)).items():
            path = Path(path_value)
            if path.exists():
                artifacts.append({
                    "kind": "report_pdf" if key == "report_pdf" else
                            "report_html" if key == "report_html" else
                            "metrics_csv" if key == "metrics" else
                            "checkpoint" if key == "checkpoint" else "matrix_h5",
                    "display_name": f"{sample_id} · CellBender {key.replace('_', ' ')}",
                    "path": str(path),
                    "mime_type": "application/pdf" if key == "report_pdf" else
                                 "text/html" if key == "report_html" else
                                 "text/csv" if key == "metrics" else "application/octet-stream",
                })
    return output_root, artifacts


def _cellbender_reusable_checkpoint(session: Session, job_id: str,
                                    params: dict) -> Path | None:
    signature = {key: value for key, value in params.items() if key != "fpr"}
    candidates = session.exec(select(ProcessingSweepCandidate).where(
        ProcessingSweepCandidate.processing_job_id == job_id,
        ProcessingSweepCandidate.section_id == "ambient_rna",
        ProcessingSweepCandidate.status.in_(["succeeded", "selected"]),
    )).all()
    for prior in candidates:
        if {key: value for key, value in prior.parameters.items() if key != "fpr"} != signature:
            continue
        artifact = session.get(Artifact, prior.output_artifact_id) if prior.output_artifact_id else None
        checkpoints = list(Path(artifact.path).rglob("ckpt.tar.gz")) if artifact else []
        if checkpoints:
            return checkpoints[0]
    return None


def _diagnose_10x(section_id: str, checkpoint: Path, artifacts_dir: Path,
                  log_path: Path, *, before: Path | None = None) -> dict:
    command = [_proc_python(), "-m", "flybase_pipeline_sdk.cli", "diagnose-10x",
               "--section", section_id, "--input", str(checkpoint),
               "--artifacts-dir", str(artifacts_dir)]
    if before:
        command += ["--before", str(before)]
    completed = _run_logged(command, log_path)
    if completed.returncode != 0:
        raise RuntimeError(f"{section_id} diagnostics exited {completed.returncode}")
    return json.loads((artifacts_dir / "section_result.json").read_text())


def _register_artifact(session: Session, *, job: ProcessingJob, path: Path, kind: str,
                       display_name: str, section_id: str | None = None,
                       task_id: str | None = None, candidate_id: str | None = None,
                       mime_type: str | None = None, retention_class: str = "diagnostic",
                       metadata: dict | None = None) -> Artifact:
    from flybase_pipeline_sdk.manifests import sha256_file

    existing = session.exec(select(Artifact).where(
        Artifact.processing_job_id == job.processing_job_id,
        Artifact.processing_sweep_candidate_id == candidate_id,
        Artifact.kind == kind,
        Artifact.path == str(path),
    )).first()
    if existing:
        return existing

    artifact = Artifact(
        artifact_id=new_id("artifact"), project_id=job.project_id,
        processing_job_id=job.processing_job_id, processing_task_run_id=task_id,
        processing_sweep_candidate_id=candidate_id, section_id=section_id, stage=section_id,
        kind=kind, display_name=display_name, path=str(path), mime_type=mime_type,
        metadata_json=metadata or {}, retention_class=retention_class,
        sha256=sha256_file(path) if path.is_file() else None,
        size_bytes=path.stat().st_size if path.is_file() else 0,
        is_downloadable=True,
    )
    session.add(artifact); session.commit(); session.refresh(artifact)
    return artifact


def _finalize_modular_job(job: ProcessingJob, plan: ProcessingPlan, upload: Upload,
                          checkpoint: Path, marker: str | None) -> None:
    run_dir = data_root() / "runs" / job.project_id / job.processing_job_id
    plan_json = run_dir / "final_plan.json"
    # SQLModel table instances loaded through SQLAlchemy can serialize with an
    # empty ``model_fields_set``. Build the subprocess contract explicitly so a
    # resumed/fresh-session finalization never emits an empty plan.
    payload = {
        "processing_plan_id": plan.processing_plan_id,
        "processing_job_id": job.processing_job_id,
        "preset_id": plan.preset_id,
        "organism": plan.organism,
        "assay": plan.assay,
        "stages": list(plan.stages),
    }
    final_names = {"analysis_h5ad_write", "viewer_prep", "register_dataset"}
    for stage in payload["stages"]:
        stage["enabled"] = stage["name"] in final_names
    plan_json.write_text(json.dumps(payload), encoding="utf-8")
    command = [_proc_python(), "-m", "flybase_pipeline_sdk.cli", "run-plan",
               "--plan", str(plan_json), "--input", str(checkpoint),
               "--out-dir", str(run_dir / "outputs"), "--config-root", str(load_settings().config_dir)]
    if marker:
        command += ["--marker-file", marker]
    _execute_job(_ExecCtx(job_id=job.processing_job_id, project_id=job.project_id,
                          cmd=command, run_dir=run_dir, organism=plan.organism,
                          assay=plan.assay, config_dir=str(load_settings().config_dir)))


def resolve_decision(session: Session, *, decision: ProcessingDecision, option_id: str | None,
                     use_recommendation: bool, selection_source: str) -> ProcessingJob:
    if decision.status == "resolved":
        return session.get(ProcessingJob, decision.processing_job_id)
    chosen_id = decision.recommended_option_id if use_recommendation else option_id
    valid = {str(option["option_id"]) for option in decision.options}
    if not chosen_id or chosen_id not in valid:
        raise ValueError("choose one of the decision options")
    chosen = session.get(ProcessingSweepCandidate, chosen_id)
    if not chosen or chosen.processing_job_id != decision.processing_job_id:
        raise ValueError("selected candidate is unavailable")
    for candidate in session.exec(select(ProcessingSweepCandidate).where(
        ProcessingSweepCandidate.processing_job_id == decision.processing_job_id,
        ProcessingSweepCandidate.section_id == decision.section_id,
    )).all():
        candidate.status = "selected" if candidate.processing_sweep_candidate_id == chosen_id else "succeeded"
        session.add(candidate)
    decision.status = "resolved"; decision.selected_option_id = chosen_id
    decision.selection_source = "rules" if use_recommendation else selection_source
    decision.resolved_at = datetime.now(timezone.utc)
    job = session.get(ProcessingJob, decision.processing_job_id)
    job.status = "running"; job.awaiting_decision_id = None
    session.add(decision); session.add(job); session.commit()
    _event(session, job.processing_job_id, "info", "Decision resolved; resuming processing",
           stage=decision.section_id, payload={"option_id": chosen_id})
    if os.environ.get("FLYBASE_JOBS_SYNC"):
        _execute_modular_job(job.processing_job_id)
    else:
        threading.Thread(target=_execute_modular_job, args=(job.processing_job_id,), daemon=True).start()
    session.refresh(job)
    return job


def start_monitor() -> None:
    """Recover and reconcile modular jobs without rerunning successful tasks."""
    global _modular_monitor_started
    with _modular_monitor_lock:
        if _modular_monitor_started:
            return
        _modular_monitor_started = True

    from ..db import get_engine

    # Local tasks cannot survive an API process restart. Mark only those without
    # scheduler ids retryable; the next reconciliation creates a new candidate.
    with Session(get_engine()) as session:
        interrupted = session.exec(select(ProcessingTaskRun).where(
            ProcessingTaskRun.status == "running"
        )).all()
        for task in interrupted:
            if not task.slurm_jobs:
                task.status = "failed"
                task.failure_summary = "worker restarted; task will be retried"
                task.finished_at = datetime.now(timezone.utc)
                candidate = session.get(ProcessingSweepCandidate, task.candidate_id) if task.candidate_id else None
                if candidate:
                    candidate.status = "failed"; session.add(candidate)
                session.add(task)
        session.commit()

    def loop() -> None:
        while True:
            try:
                with Session(get_engine()) as session:
                    jobs = session.exec(select(ProcessingJob).where(
                        ProcessingJob.status == "running"
                    )).all()
                    for job in jobs:
                        plan = session.get(ProcessingPlan, job.processing_plan_id)
                        if not plan or not plan.sections:
                            continue
                        active = session.exec(select(ProcessingTaskRun).where(
                            ProcessingTaskRun.processing_job_id == job.processing_job_id,
                            ProcessingTaskRun.status == "running",
                        )).first()
                        if not active:
                            threading.Thread(target=_execute_modular_job,
                                             args=(job.processing_job_id,), daemon=True).start()
            except Exception:
                pass
            time.sleep(int(os.environ.get("FLYBASE_PROCESSING_POLL_SECONDS", "15")))

    threading.Thread(target=loop, daemon=True, name="flybase-processing-monitor").start()


@dataclass
class _ExecCtx:
    job_id: str
    project_id: str
    cmd: list[str]
    run_dir: Path
    organism: str
    assay: str
    config_dir: str


# run-plan stages print "[stage_name] message" — surface each as a live event.
_STAGE_LINE = re.compile(r"^\[([a-z_]+)\]\s*(.*)")
_STAGE_PRETTY = {
    "validate_input": "Validating input", "qc": "Quality control", "qc_filter": "Filtering cells",
    "normalize": "Normalizing + PCA", "integration": "Batch integration",
    "clustering": "Clustering + UMAP", "annotation": "Annotating cell types",
    "viewer_prep": "Preparing viewer", "score": "Scoring markers",
}


def _execute_job(ctx: _ExecCtx) -> None:
    """Run the pipeline subprocess, streaming a JobEvent per stage, then register."""
    from ..db import get_engine

    engine = get_engine()

    def _emit(level: str, message: str, stage: str | None = None) -> None:
        with Session(engine) as s:
            s.add(JobEvent(event_id=new_id("job_event"), processing_job_id=ctx.job_id,
                           timestamp=datetime.now(timezone.utc), level=level, stage=stage, message=message))
            s.commit()

    def _set(**fields) -> None:
        with Session(engine) as s:
            j = s.get(ProcessingJob, ctx.job_id)
            for k, v in fields.items():
                setattr(j, k, v)
            s.add(j)
            s.commit()

    log = ctx.run_dir / "run.log"
    result_path = ctx.run_dir / "outputs" / "result.json"
    reusable_result = False
    if result_path.exists():
        try:
            prior_result = json.loads(result_path.read_text())
            reusable_result = all(
                Path(prior_result[key]).is_file() for key in ("analysis_h5ad", "viewer_h5ad")
            )
        except (KeyError, OSError, json.JSONDecodeError):
            reusable_result = False
    # PYTHONUNBUFFERED so the child flushes each "[stage]" line immediately —
    # otherwise it block-buffers stdout (piped) and every event arrives at the end.
    env = {**os.environ, "FLYBASE_CONFIG_DIR": ctx.config_dir,
           "HDF5_USE_FILE_LOCKING": "FALSE", "PYTHONUNBUFFERED": "1"}
    if reusable_result:
        _emit("info", "Recovered validated final outputs; resuming registration", stage="finalization")
    else:
        proc = subprocess.Popen(ctx.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, env=env)
        seen: set[str] = set()
        with log.open("w", encoding="utf-8") as lf:
            for line in proc.stdout:  # type: ignore[union-attr]
                lf.write(line)
                m = _STAGE_LINE.match(line.strip())
                if m:
                    stage = m.group(1)
                    pretty = _STAGE_PRETTY.get(stage, stage.replace("_", " ").capitalize())
                    if stage not in seen:  # one event per stage entry
                        seen.add(stage)
                        _set(current_stage=stage)
                        _emit("info", pretty, stage=stage)
        proc.wait()

        if proc.returncode != 0:
            tail = "\n".join(log.read_text().splitlines()[-25:]) if log.exists() else ""
            _set(status="failed", failure_summary=f"pipeline failed (exit {proc.returncode})",
                 finished_at=datetime.now(timezone.utc), current_stage=None)
            _emit("error", f"pipeline failed; log tail:\n{tail}")
            return

    if not result_path.exists():
        _set(status="failed", failure_summary="run produced no result.json",
             finished_at=datetime.now(timezone.utc))
        _emit("error", "run produced no result.json")
        return
    result = json.loads(result_path.read_text())
    if not (result.get("analysis_contract_ok") and result.get("viewer_contract_ok")):
        _set(status="failed", failure_summary=f"output contracts failed: {result.get('contract_errors')}",
             finished_at=datetime.now(timezone.utc))
        _emit("error", f"output contracts failed: {result.get('contract_errors')}")
        return

    with Session(engine) as s:
        ds = s.exec(select(Dataset).where(Dataset.source_processing_job_id == ctx.job_id)).first()
        if not ds:
            ds = dataset_service.register_dataset(
                s, project_id=ctx.project_id, name=f"Dataset from {ctx.job_id[:12]}",
                organism=ctx.organism, assay=ctx.assay,
                viewer_h5ad_path=result["viewer_h5ad"], analysis_h5ad_path=result["analysis_h5ad"],
                sidecar_dir=result.get("sidecar_dir"), default_color=result.get("default_color"),
                n_obs=int(result.get("n_obs", 0)), n_vars=int(result.get("n_vars", 0)),
                obs_columns=list(result.get("obs_columns", [])), source_processing_job_id=ctx.job_id,
            )
        dataset_id = ds.dataset_id
        job_row = s.get(ProcessingJob, ctx.job_id)
        _register_artifact(s, job=job_row, path=Path(result["analysis_h5ad"]),
                           kind="analysis_h5ad", display_name="Analysis H5AD",
                           section_id="finalization", mime_type="application/x-hdf5",
                           retention_class="selected_checkpoint")
        _register_artifact(s, job=job_row, path=Path(result["viewer_h5ad"]),
                           kind="viewer_h5ad", display_name="Viewer H5AD",
                           section_id="finalization", mime_type="application/x-hdf5",
                           retention_class="selected_checkpoint")
        manifest = ctx.run_dir / "outputs" / "run_manifest.json"
        if manifest.exists():
            _register_artifact(s, job=job_row, path=manifest, kind="manifest",
                               display_name="Run manifest", section_id="finalization",
                               mime_type="application/json")
    _set(status="succeeded", finished_at=datetime.now(timezone.utc), current_stage=None,
         current_section_id=None, result_dataset_id=dataset_id)
    _emit("info", f"Done — registered dataset {dataset_id}")


def _fail(session: Session, job: ProcessingJob, summary: str) -> ProcessingJob:
    job.status = "failed"
    job.failure_summary = summary
    job.finished_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    _event(session, job.processing_job_id, "error", summary)
    session.refresh(job)
    return job

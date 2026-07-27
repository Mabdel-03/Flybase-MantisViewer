"""Plan service — bridges the API to the SDK planner and persists the plan."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from flybase_pipeline_sdk.intake import inspect_upload
from flybase_pipeline_sdk.models import ProcessingOptions
from flybase_pipeline_sdk.catalog import (
    candidate_count,
    method_for,
    unavailable_method_reasons,
    validate_sections,
)
from flybase_pipeline_sdk.planning import (
    STAGE_ORDER,
    PlanBlockedError,
    _load_slurm_profiles,
    _resources_for,
    create_processing_plan,
)
from flybase_shared.schemas import ComputeEstimate, ProcessingSection
from flybase_pipeline_sdk.references import load_reference_registry, resolve_reference
from flybase_shared.ids import new_id

from ..config import load_settings
from ..models.db_models import DatasetInput, ProcessingPlan as DBPlan, Upload
from .upload_service import upload_source_dir


def build_and_store_plan(
    session: Session,
    *,
    upload: Upload,
    project_id: str,
    organism: str | None,
    assay: str | None,
    reference_id: str | None,
    marker_file_id: str | None,
    preset_id: str,
    experience_mode: str,
    options: dict,
) -> DBPlan:
    """Inspect the upload, resolve the reference, build the plan, and persist it."""
    settings = load_settings()
    inspection = inspect_upload(upload_source_dir(upload))
    if not inspection.ok:
        raise PlanBlockedError(f"upload not usable: {inspection.errors}")

    reference = None
    if reference_id:
        registry = load_reference_registry(settings.config_dir)
        reference = resolve_reference(organism or "", reference_id, registry)
    if str(inspection.input_kind) == "fastq_bundle":
        if not reference or not reference.cellranger_compatible:
            raise PlanBlockedError("FASTQ GEX processing requires a Cell Ranger-compatible reference")
        if not reference.path_on_hpc:
            raise PlanBlockedError("the selected Cell Ranger reference has no deployment path")

    # Persist the validated biological input.
    di = DatasetInput(
        dataset_input_id=new_id("dataset_input"),
        upload_id=upload.upload_id,
        project_id=project_id,
        input_kind=str(inspection.input_kind),
        organism=organism or str(inspection.organism_guess),
        assay=assay or str(inspection.assay_guess),
        reference_id=reference_id,
        marker_file_id=marker_file_id,
        needs_cellranger=inspection.needs_cellranger,
        needs_cellbender=inspection.needs_cellbender,
        needs_processing=inspection.needs_processing,
        warnings=list(inspection.warnings),
    )
    session.add(di)

    opts = ProcessingOptions(
        preset_id=preset_id,
        experience_mode=experience_mode,
        organism=organism,
        assay=assay,
        reference_id=reference_id,
        marker_file_id=marker_file_id,
        **{k: v for k, v in options.items() if k in ProcessingOptions.model_fields},
    )
    plan = create_processing_plan(
        inspection,
        options=opts,
        dataset_input_id=di.dataset_input_id,
        project_id=project_id,
        reference=reference,
        config_root=settings.config_dir,
    )
    capability_errors = unavailable_method_reasons(plan.sections)
    if capability_errors:
        raise PlanBlockedError("; ".join(capability_errors))

    db_plan = DBPlan(
        processing_plan_id=plan.processing_plan_id,
        project_id=project_id,
        dataset_input_id=di.dataset_input_id,
        pipeline_sdk_version=plan.pipeline_sdk_version,
        preset_id=plan.preset_id,
        status=str(plan.status),
        organism=str(plan.organism),
        assay=str(plan.assay),
        reference_id=plan.reference_id,
        experience_mode=str(plan.experience_mode),
        catalog_version=plan.catalog_version,
        revision=plan.revision,
        sections=[s.model_dump(mode="json") for s in plan.sections],
        stages=[s.model_dump() for s in plan.stages],
        decisions=[d.model_dump() for d in plan.decisions],
        compute_estimate=plan.compute_estimate.model_dump(mode="json"),
        created_at=plan.created_at,
        updated_at=plan.updated_at,
        finalized_at=plan.finalized_at,
    )
    session.add(db_plan)
    session.commit()
    session.refresh(db_plan)
    return db_plan


def validate_plan_sections(plan: DBPlan, sections: list[ProcessingSection], *,
                           input_kind: str = "h5ad_counts",
                           require_dependencies: bool = True) -> tuple[list[str], dict]:
    """Validate an editable plan and return its recomputed cost estimate."""
    errors = validate_sections(
        sections, input_kind=input_kind, require_dependencies=require_dependencies
    )
    candidates = sum(candidate_count(s) for s in sections if s.enabled)
    tasks = sum(candidate_count(s) * max(1, len(method_for(s).stage_names))
                for s in sections if s.enabled)
    estimate = ComputeEstimate(
        candidate_count=candidates, task_count=tasks, cpu_hours=round(candidates * 0.5, 2),
        gpu_hours=round(sum(candidate_count(s) for s in sections
                            if s.enabled and s.module_id == "ambient_rna") * 2.0, 2),
        warning="Large sweep; review compute before finalizing" if candidates > 24 else None,
    ).model_dump(mode="json")
    return errors, estimate


def update_draft_plan(session: Session, *, plan: DBPlan, revision: int,
                      sections: list[ProcessingSection], input_kind: str) -> DBPlan:
    if plan.status != "draft":
        raise ValueError("finalized or submitted plans are immutable")
    if plan.revision != revision:
        raise RuntimeError(f"plan revision changed (expected {revision}, current {plan.revision})")
    errors, estimate = validate_plan_sections(
        plan, sections, input_kind=input_kind, require_dependencies=False
    )
    if errors:
        raise PlanBlockedError("; ".join(errors))
    plan.sections = [s.model_dump(mode="json") for s in sections]
    plan.stages = _compile_stage_dicts(sections)
    plan.compute_estimate = estimate
    plan.revision += 1
    plan.updated_at = datetime.now(timezone.utc)
    session.add(plan); session.commit(); session.refresh(plan)
    return plan


def finalize_plan(session: Session, plan: DBPlan, *, input_kind: str) -> DBPlan:
    if plan.status == "ready":
        return plan
    if plan.status != "draft":
        raise ValueError("only draft plans can be finalized")
    sections = [ProcessingSection.model_validate(s) for s in plan.sections]
    errors, estimate = validate_plan_sections(plan, sections, input_kind=input_kind)
    if errors:
        raise PlanBlockedError("; ".join(errors))
    plan.stages = _compile_stage_dicts(sections)
    plan.compute_estimate = estimate
    plan.status = "ready"
    plan.revision += 1
    plan.updated_at = datetime.now(timezone.utc)
    plan.finalized_at = plan.updated_at
    session.add(plan); session.commit(); session.refresh(plan)
    return plan


def plan_input_kind(session: Session, plan: DBPlan) -> str:
    di = session.get(DatasetInput, plan.dataset_input_id)
    return di.input_kind if di else "unknown"


def _compile_stage_dicts(sections: list[ProcessingSection]) -> list[dict]:
    profiles = _load_slurm_profiles(load_settings().config_dir)
    selected: dict[str, tuple[str, list[str]]] = {}
    for section in sections:
        if not section.enabled:
            continue
        method = method_for(section)
        for name in method.stage_names:
            selected[name] = (section.reason or method.description, section.expected_diagnostics)
    stages = []
    previous = None
    for index, name in enumerate(STAGE_ORDER, 1):
        enabled = name in selected
        reason, artifacts = selected.get(name, ("not selected", []))
        resources = _resources_for(name, profiles) if enabled else None
        stages.append({"stage_id": f"stage_{index}", "name": name, "enabled": enabled,
                       "reason": reason, "depends_on": [previous] if enabled and previous else [],
                       "resources": resources.model_dump(mode="json") if resources else None,
                       "expected_artifacts": artifacts})
        if enabled:
            previous = name
    return stages

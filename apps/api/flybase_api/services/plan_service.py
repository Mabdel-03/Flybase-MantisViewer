"""Plan service — bridges the API to the SDK planner and persists the plan."""

from __future__ import annotations

from sqlmodel import Session

from flybase_pipeline_sdk.intake import inspect_upload
from flybase_pipeline_sdk.models import ProcessingOptions
from flybase_pipeline_sdk.planning import PlanBlockedError, create_processing_plan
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
        stages=[s.model_dump() for s in plan.stages],
        decisions=[d.model_dump() for d in plan.decisions],
        created_at=plan.created_at,
    )
    session.add(db_plan)
    session.commit()
    session.refresh(db_plan)
    return db_plan

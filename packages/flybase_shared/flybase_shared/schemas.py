"""Pydantic v2 models for the core product objects (Build_Plan §5).

These are the single source of truth. ``schemas/*.schema.json`` are generated
from them (scripts/gen_schemas.py) and the TS types are generated from those
JSON schemas (scripts/gen_ts_types.sh), so backend and frontend cannot drift.
The DB models (apps/api) mirror these field-for-field.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .enums import (
    ApprovalPolicy,
    Assay,
    CheckpointMode,
    DatasetStatus,
    EventLevel,
    ExperienceMode,
    GeneIdNamespace,
    InputKind,
    JobStatus,
    Organism,
    PlanStatus,
    SelectionSource,
    UploadProtocol,
    UploadStatus,
    ViewerMode,
    ViewerSessionStatus,
)


class _Base(BaseModel):
    model_config = ConfigDict(use_enum_values=True, extra="forbid")


# ---------------------------------------------------------------------------
# §5.1 Project / §5.2 Upload / §5.3 UploadFile
# ---------------------------------------------------------------------------
class Project(_Base):
    project_id: str
    name: str
    owner_user_id: str
    visibility: str = "private"
    created_at: datetime


class Upload(_Base):
    upload_id: str
    project_id: str
    created_by: str
    status: UploadStatus = UploadStatus.CREATED
    upload_protocol: UploadProtocol = UploadProtocol.LOCAL_PATH_DEV
    total_bytes: int = 0
    file_count: int = 0
    created_at: datetime
    completed_at: datetime | None = None


class UploadFile(_Base):
    upload_file_id: str
    upload_id: str
    original_name: str
    safe_name: str
    relative_path: str
    size_bytes: int
    sha256: str | None = None
    kind_guess: str = "unknown"
    mime_type: str | None = None
    validation_status: str = "pending"


# ---------------------------------------------------------------------------
# §5.4 DatasetInput
# ---------------------------------------------------------------------------
class DatasetInput(_Base):
    dataset_input_id: str
    upload_id: str
    project_id: str
    input_kind: InputKind = InputKind.UNKNOWN
    organism: Organism = Organism.UNKNOWN
    assay: Assay = Assay.UNKNOWN
    gene_id_namespace: GeneIdNamespace = GeneIdNamespace.UNKNOWN
    reference_id: str | None = None
    sample_sheet_id: str | None = None
    marker_file_id: str | None = None
    needs_cellranger: bool = False
    needs_cellbender: bool = False
    needs_processing: bool = True
    needs_annotation: bool = True
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# §5.5 ReferenceGenome / §5.6 MarkerFile
# ---------------------------------------------------------------------------
class ReferenceGenome(_Base):
    reference_id: str
    display_name: str
    organism: Organism
    build: str
    provider: str = "admin"
    path_on_hpc: str | None = None
    cellranger_compatible: bool = False
    gene_id_namespace: GeneIdNamespace = GeneIdNamespace.UNKNOWN
    gene_symbol_column: str | None = None
    alias_table_path: str | None = None
    active: bool = True
    created_at: datetime | None = None


class MarkerFile(_Base):
    marker_file_id: str
    project_id: str
    organism: Organism = Organism.UNKNOWN
    gene_id_namespace: GeneIdNamespace = GeneIdNamespace.SYMBOL
    format_version: str = "flybase_marker_v1"
    path: str
    validated: bool = False
    n_cell_types: int = 0
    n_markers: int = 0
    n_markers_mapped_to_reference: int | None = None
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# §5.7 ProcessingPlan (+ stages/decisions) / §5.8 ProcessingJob / §5.9 JobEvent
# ---------------------------------------------------------------------------
class StageResources(_Base):
    profile: str
    cpus: int
    mem_gb: int
    gpus: int = 0
    time_minutes: int


class PlanStage(_Base):
    stage_id: str
    name: str
    enabled: bool
    reason: str = ""
    depends_on: list[str] = Field(default_factory=list)
    resources: StageResources | None = None
    expected_artifacts: list[str] = Field(default_factory=list)


class ParameterChoice(_Base):
    mode: Literal["fixed", "sweep"] = "fixed"
    value: Any = None
    values: list[Any] = Field(default_factory=list)


class ProcessingSection(_Base):
    section_id: str
    module_id: str
    title: str
    method_id: str
    enabled: bool = True
    required: bool = False
    approval_policy: ApprovalPolicy = ApprovalPolicy.AUTOMATIC
    reason: str = ""
    parameters: dict[str, ParameterChoice] = Field(default_factory=dict)
    expected_diagnostics: list[str] = Field(default_factory=list)
    estimated_candidates: int = 1


class ComputeEstimate(_Base):
    candidate_count: int = 0
    task_count: int = 0
    cpu_hours: float = 0.0
    gpu_hours: float = 0.0
    warning: str | None = None


class PlanDecision(_Base):
    decision_key: str
    mode: CheckpointMode = CheckpointMode.AUTO_WITH_REVIEW
    default_value: Any = "auto"
    allowed_values: list[Any] | None = None
    evidence_artifacts: list[str] = Field(default_factory=list)


class ProcessingPlan(_Base):
    processing_plan_id: str
    project_id: str
    dataset_input_id: str
    pipeline_sdk_version: str
    preset_id: str = "custom"
    status: PlanStatus = PlanStatus.DRAFT
    organism: Organism
    assay: Assay
    reference_id: str | None = None
    experience_mode: ExperienceMode = ExperienceMode.AUTOMATIC
    catalog_version: str = "processing_catalog_v1"
    revision: int = 1
    sections: list[ProcessingSection] = Field(default_factory=list)
    stages: list[PlanStage] = Field(default_factory=list)
    decisions: list[PlanDecision] = Field(default_factory=list)
    compute_estimate: ComputeEstimate = Field(default_factory=ComputeEstimate)
    created_at: datetime
    updated_at: datetime | None = None
    finalized_at: datetime | None = None


class SlurmJobRef(_Base):
    stage: str
    slurm_id: str
    array_spec: str | None = None


class ProcessingJob(_Base):
    processing_job_id: str
    processing_plan_id: str
    project_id: str
    status: JobStatus = JobStatus.QUEUED
    submitted_by: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    current_stage: str | None = None
    current_section_id: str | None = None
    awaiting_decision_id: str | None = None
    result_dataset_id: str | None = None
    execution_backend: str = "local"
    slurm_jobs: list[SlurmJobRef] = Field(default_factory=list)
    failure_summary: str | None = None


class JobEvent(_Base):
    event_id: str
    processing_job_id: str
    timestamp: datetime
    level: EventLevel = EventLevel.INFO
    stage: str | None = None
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ProcessingTaskRun(_Base):
    processing_task_run_id: str
    processing_job_id: str
    section_id: str
    stage_name: str
    candidate_id: str | None = None
    attempt: int = 1
    status: str = "pending"
    parameters: dict[str, Any] = Field(default_factory=dict)
    slurm_jobs: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    input_artifact_id: str | None = None
    output_artifact_id: str | None = None
    failure_summary: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ProcessingSweepCandidate(_Base):
    processing_sweep_candidate_id: str
    processing_job_id: str
    section_id: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"
    score: float | None = None
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    recommendation_reason: str | None = None
    output_artifact_id: str | None = None
    created_at: datetime


class ProcessingDecision(_Base):
    processing_decision_id: str
    processing_job_id: str
    section_id: str
    kind: str
    status: str = "pending"
    prompt: str
    options: list[dict[str, Any]] = Field(default_factory=list)
    recommended_option_id: str | None = None
    recommendation: dict[str, Any] = Field(default_factory=dict)
    selected_option_id: str | None = None
    selection_source: SelectionSource | None = None
    created_at: datetime
    resolved_at: datetime | None = None


# ---------------------------------------------------------------------------
# §5.10 Artifact / §5.11 Dataset / §5.12 ViewerSession
# ---------------------------------------------------------------------------
class Artifact(_Base):
    artifact_id: str
    project_id: str
    processing_job_id: str | None = None
    analysis_run_id: str | None = None
    processing_task_run_id: str | None = None
    processing_sweep_candidate_id: str | None = None
    section_id: str | None = None
    stage: str | None = None
    kind: str
    display_name: str
    path: str
    mime_type: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    retention_class: str = "diagnostic"
    sha256: str | None = None
    size_bytes: int = 0
    created_at: datetime
    is_downloadable: bool = True


class Dataset(_Base):
    dataset_id: str
    project_id: str
    name: str
    organism: Organism
    assay: Assay
    source_processing_job_id: str | None = None
    status: DatasetStatus = DatasetStatus.AVAILABLE
    analysis_h5ad_artifact_id: str | None = None
    viewer_h5ad_artifact_id: str | None = None
    sidecar_artifact_id: str | None = None
    default_embedding: str = "X_umap"
    default_color: str | None = None
    n_obs: int = 0
    n_vars: int = 0
    obs_columns: list[str] = Field(default_factory=list)
    analysis_profile: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class MetadataAttachment(_Base):
    metadata_attachment_id: str
    dataset_id: str
    project_id: str
    created_by: str
    display_name: str
    path: str
    key_column: str
    profile: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AnalysisResource(_Base):
    analysis_resource_id: str
    project_id: str | None = None
    name: str
    kind: str
    organism: Organism
    gene_id_namespace: GeneIdNamespace = GeneIdNamespace.UNKNOWN
    version: str
    path: str
    sha256: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: str = "available"
    created_at: datetime


class AnalysisRun(_Base):
    analysis_run_id: str
    dataset_id: str
    project_id: str
    submitted_by: str
    name: str
    analysis_type: str
    status: JobStatus = JobStatus.QUEUED
    spec: dict[str, Any]
    current_stage: str | None = None
    slurm_jobs: list[dict[str, Any]] = Field(default_factory=list)
    retry_count: int = 0
    result_summary: dict[str, Any] = Field(default_factory=dict)
    failure_summary: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AnalysisEvent(_Base):
    analysis_event_id: str
    analysis_run_id: str
    timestamp: datetime
    level: EventLevel = EventLevel.INFO
    stage: str | None = None
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AnalysisCache(_Base):
    analysis_cache_id: str
    dataset_id: str
    project_id: str
    source_analysis_run_id: str | None = None
    kind: str
    cache_key: str
    path: str
    manifest: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ViewerSession(_Base):
    viewer_session_id: str
    dataset_id: str
    project_id: str
    status: ViewerSessionStatus = ViewerSessionStatus.STARTING
    mode: ViewerMode = ViewerMode.SLEEK
    slurm_id: str | None = None
    internal_url: str | None = None
    proxy_url: str | None = None
    created_at: datetime
    last_accessed_at: datetime | None = None


# Registry: object name -> model, used by schema generation + tests.
CORE_MODELS: dict[str, type[_Base]] = {
    "project": Project,
    "upload": Upload,
    "upload_file": UploadFile,
    "dataset_input": DatasetInput,
    "reference": ReferenceGenome,
    "marker_file": MarkerFile,
    "processing_plan": ProcessingPlan,
    "processing_job": ProcessingJob,
    "processing_task_run": ProcessingTaskRun,
    "processing_sweep_candidate": ProcessingSweepCandidate,
    "processing_decision": ProcessingDecision,
    "job_event": JobEvent,
    "artifact": Artifact,
    "dataset": Dataset,
    "metadata_attachment": MetadataAttachment,
    "analysis_resource": AnalysisResource,
    "analysis_run": AnalysisRun,
    "analysis_event": AnalysisEvent,
    "analysis_cache": AnalysisCache,
    "viewer_session": ViewerSession,
}

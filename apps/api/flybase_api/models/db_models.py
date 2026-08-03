"""SQLModel tables — the MVP subset of Build_Plan §13.

Each table mirrors the corresponding ``flybase_shared.schemas`` Pydantic model
field-for-field. List/dict fields are stored as JSON columns. Enum values are
stored as plain strings (the Pydantic layer validates them). Deferred tables
(users, project_members, *_versions, tool_invocations, slurm_jobs) are omitted;
Slurm ids are folded into ``job_events.payload`` for the MVP.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, Index
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Project(SQLModel, table=True):
    __tablename__ = "projects"
    project_id: str = Field(primary_key=True)
    name: str
    owner_user_id: str
    visibility: str = "private"
    created_at: datetime = Field(default_factory=_utcnow)


class Upload(SQLModel, table=True):
    __tablename__ = "uploads"
    upload_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    created_by: str
    status: str = "created"
    upload_protocol: str = "local_path_dev"
    # For local_path_dev: the resolved, immutable source directory intake reads.
    source_root: Optional[str] = None
    total_bytes: int = 0
    file_count: int = 0
    created_at: datetime = Field(default_factory=_utcnow)
    completed_at: Optional[datetime] = None


class UploadFile(SQLModel, table=True):
    __tablename__ = "upload_files"
    upload_file_id: str = Field(primary_key=True)
    upload_id: str = Field(foreign_key="uploads.upload_id", index=True)
    original_name: str
    safe_name: str
    relative_path: str
    size_bytes: int = 0
    sha256: Optional[str] = None
    kind_guess: str = "unknown"
    mime_type: Optional[str] = None
    validation_status: str = "pending"


class UploadInspection(SQLModel, table=True):
    __tablename__ = "upload_inspections"
    upload_id: str = Field(primary_key=True, foreign_key="uploads.upload_id")
    input_kind: str = "unknown"
    organism_guess: str = "unknown"
    report: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


class DatasetInput(SQLModel, table=True):
    __tablename__ = "dataset_inputs"
    dataset_input_id: str = Field(primary_key=True)
    upload_id: str = Field(foreign_key="uploads.upload_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    input_kind: str = "unknown"
    organism: str = "unknown"
    assay: str = "unknown"
    gene_id_namespace: str = "unknown"
    reference_id: Optional[str] = None
    marker_file_id: Optional[str] = None
    needs_cellranger: bool = False
    needs_cellbender: bool = False
    needs_processing: bool = True
    needs_annotation: bool = True
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class ReferenceGenome(SQLModel, table=True):
    __tablename__ = "references"
    reference_id: str = Field(primary_key=True)
    display_name: str
    organism: str
    build: str
    provider: str = "admin"
    path_on_hpc: Optional[str] = None
    cellranger_compatible: bool = False
    gene_id_namespace: str = "unknown"
    gene_symbol_column: Optional[str] = None
    alias_table_path: Optional[str] = None
    active: bool = True
    created_at: datetime = Field(default_factory=_utcnow)


class MarkerFile(SQLModel, table=True):
    __tablename__ = "marker_files"
    marker_file_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    organism: str = "unknown"
    gene_id_namespace: str = "symbol"
    format_version: str = "flybase_marker_v1"
    path: str
    validated: bool = False
    n_cell_types: int = 0
    n_markers: int = 0
    n_markers_mapped_to_reference: Optional[int] = None
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class ProcessingPlan(SQLModel, table=True):
    __tablename__ = "processing_plans"
    processing_plan_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    dataset_input_id: str = Field(foreign_key="dataset_inputs.dataset_input_id", index=True)
    pipeline_sdk_version: str
    preset_id: str = "custom"
    status: str = "draft"
    organism: str
    assay: str
    reference_id: Optional[str] = None
    experience_mode: str = "automatic"
    catalog_version: str = "processing_catalog_v1"
    revision: int = 1
    sections: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    stages: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    decisions: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    compute_estimate: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: Optional[datetime] = None
    finalized_at: Optional[datetime] = None


class ProcessingJob(SQLModel, table=True):
    __tablename__ = "processing_jobs"
    processing_job_id: str = Field(primary_key=True)
    processing_plan_id: str = Field(foreign_key="processing_plans.processing_plan_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    status: str = "queued"
    submitted_by: str
    created_at: datetime = Field(default_factory=_utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    current_stage: Optional[str] = None
    current_section_id: Optional[str] = None
    awaiting_decision_id: Optional[str] = None
    result_dataset_id: Optional[str] = None
    execution_backend: str = "local"
    slurm_jobs: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    failure_summary: Optional[str] = None


class JobEvent(SQLModel, table=True):
    __tablename__ = "job_events"
    __table_args__ = (Index("ix_job_events_job_ts", "processing_job_id", "timestamp"),)
    event_id: str = Field(primary_key=True)
    processing_job_id: str = Field(foreign_key="processing_jobs.processing_job_id", index=True)
    timestamp: datetime = Field(default_factory=_utcnow)
    level: str = "info"
    stage: Optional[str] = None
    message: str = ""
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class ProcessingTaskRun(SQLModel, table=True):
    __tablename__ = "processing_task_runs"
    __table_args__ = (Index("ix_processing_task_job_section", "processing_job_id", "section_id"),)
    processing_task_run_id: str = Field(primary_key=True)
    processing_job_id: str = Field(foreign_key="processing_jobs.processing_job_id", index=True)
    section_id: str = Field(index=True)
    stage_name: str
    candidate_id: Optional[str] = Field(default=None, index=True)
    attempt: int = 1
    status: str = "pending"
    parameters: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    slurm_jobs: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    metrics: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    input_artifact_id: Optional[str] = None
    output_artifact_id: Optional[str] = None
    failure_summary: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class ProcessingSweepCandidate(SQLModel, table=True):
    __tablename__ = "processing_sweep_candidates"
    __table_args__ = (Index("ix_processing_candidate_job_section", "processing_job_id", "section_id"),)
    processing_sweep_candidate_id: str = Field(primary_key=True)
    processing_job_id: str = Field(foreign_key="processing_jobs.processing_job_id", index=True)
    section_id: str = Field(index=True)
    parameters: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    status: str = "pending"
    score: Optional[float] = None
    score_breakdown: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    recommendation_reason: Optional[str] = None
    output_artifact_id: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow)


class ProcessingDecision(SQLModel, table=True):
    __tablename__ = "processing_decisions"
    __table_args__ = (Index("ix_processing_decision_job_status", "processing_job_id", "status"),)
    processing_decision_id: str = Field(primary_key=True)
    processing_job_id: str = Field(foreign_key="processing_jobs.processing_job_id", index=True)
    section_id: str = Field(index=True)
    kind: str
    status: str = "pending"
    prompt: str
    options: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    recommended_option_id: Optional[str] = None
    recommendation: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    selected_option_id: Optional[str] = None
    selection_source: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow)
    resolved_at: Optional[datetime] = None


class Artifact(SQLModel, table=True):
    __tablename__ = "artifacts"
    artifact_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    processing_job_id: Optional[str] = Field(default=None, index=True)
    analysis_run_id: Optional[str] = Field(default=None, foreign_key="analysis_runs.analysis_run_id", index=True)
    processing_task_run_id: Optional[str] = Field(default=None, index=True)
    processing_sweep_candidate_id: Optional[str] = Field(default=None, index=True)
    section_id: Optional[str] = Field(default=None, index=True)
    stage: Optional[str] = None
    kind: str
    display_name: str
    path: str
    mime_type: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    retention_class: str = "diagnostic"
    sha256: Optional[str] = None
    size_bytes: int = 0
    created_at: datetime = Field(default_factory=_utcnow)
    is_downloadable: bool = True


class Dataset(SQLModel, table=True):
    __tablename__ = "datasets"
    dataset_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    name: str
    organism: str
    assay: str
    source_processing_job_id: Optional[str] = None
    status: str = "available"
    analysis_h5ad_artifact_id: Optional[str] = None
    viewer_h5ad_artifact_id: Optional[str] = None
    sidecar_artifact_id: Optional[str] = None
    default_embedding: str = "X_umap"
    default_color: Optional[str] = None
    n_obs: int = 0
    n_vars: int = 0
    obs_columns: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    analysis_profile: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


class GeneBag(SQLModel, table=True):
    """A user-visible, reusable set of genes for interpretation workflows."""

    __tablename__ = "gene_bags"
    gene_bag_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    dataset_id: Optional[str] = Field(default=None, foreign_key="datasets.dataset_id", index=True)
    name: str
    description: str = ""
    genes: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    source: str = "manual"
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    created_by: str
    created_at: datetime = Field(default_factory=_utcnow)


class MetadataAttachment(SQLModel, table=True):
    __tablename__ = "metadata_attachments"
    metadata_attachment_id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    created_by: str
    display_name: str
    path: str
    key_column: str
    profile: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


class AnalysisResource(SQLModel, table=True):
    __tablename__ = "analysis_resources"
    analysis_resource_id: str = Field(primary_key=True)
    project_id: Optional[str] = Field(default=None, foreign_key="projects.project_id", index=True)
    name: str
    kind: str = Field(index=True)
    organism: str = Field(index=True)
    gene_id_namespace: str = "unknown"
    version: str
    path: str
    sha256: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    status: str = "available"
    created_at: datetime = Field(default_factory=_utcnow)


class AnalysisRun(SQLModel, table=True):
    __tablename__ = "analysis_runs"
    __table_args__ = (Index("ix_analysis_runs_project_created", "project_id", "created_at"),)
    analysis_run_id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    submitted_by: str
    name: str
    analysis_type: str = Field(index=True)
    status: str = "queued"
    spec: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    current_stage: Optional[str] = None
    slurm_jobs: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    retry_count: int = 0
    result_summary: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    failure_summary: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class AnalysisEvent(SQLModel, table=True):
    __tablename__ = "analysis_events"
    __table_args__ = (Index("ix_analysis_events_run_ts", "analysis_run_id", "timestamp"),)
    analysis_event_id: str = Field(primary_key=True)
    analysis_run_id: str = Field(foreign_key="analysis_runs.analysis_run_id", index=True)
    timestamp: datetime = Field(default_factory=_utcnow)
    level: str = "info"
    stage: Optional[str] = None
    message: str = ""
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class AnalysisCache(SQLModel, table=True):
    __tablename__ = "analysis_caches"
    __table_args__ = (Index("ux_analysis_cache_key", "project_id", "cache_key", unique=True),)
    analysis_cache_id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    source_analysis_run_id: Optional[str] = Field(default=None, foreign_key="analysis_runs.analysis_run_id", index=True)
    kind: str = Field(index=True)
    cache_key: str
    path: str
    manifest: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


class ViewerSession(SQLModel, table=True):
    __tablename__ = "viewer_sessions"
    __table_args__ = (Index("ix_viewer_sessions_ds_status", "dataset_id", "status"),)
    viewer_session_id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    status: str = "starting"
    mode: str = "sleek"
    slurm_id: Optional[str] = None
    internal_url: Optional[str] = None
    proxy_url: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow)
    last_accessed_at: Optional[datetime] = None


class ScientificSession(SQLModel, table=True):
    """Persistent scientific memory for one dataset+user research session."""

    __tablename__ = "scientific_sessions"
    __table_args__ = (Index("ix_sci_session_ds_user", "dataset_id", "user_id"),)
    id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    user_id: str = Field(index=True)
    state: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: Optional[datetime] = None


class Finding(SQLModel, table=True):
    """A structured scientific observation produced by an analysis."""

    __tablename__ = "findings"
    __table_args__ = (Index("ix_findings_ds_category", "dataset_id", "category"),)
    id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    scientific_session_id: Optional[str] = Field(default=None, foreign_key="scientific_sessions.id", index=True)
    source_analysis_id: Optional[str] = Field(default=None, foreign_key="analysis_runs.analysis_run_id", index=True)
    category: str = Field(index=True)  # "pathway", "cell_type", "gene", "proportion", "tf", "regulon"
    entity: str  # e.g. "Notch signaling", "Enteroblast"
    direction: str = ""  # "upregulated", "downregulated", "increased", "decreased", "unchanged"
    confidence: float = 0.5
    evidence: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    source: str = "auto"  # "auto" (extracted from analysis), "manual" (user-created via hypothesis)
    created_at: datetime = Field(default_factory=_utcnow)


class EvidenceEdge(SQLModel, table=True):
    """A relationship edge in the scientific evidence graph.

    Examples:
    - gene=Notch → belongs_to → pathway=Notch signaling
    - finding=id1 → supports → hypothesis=id2
    - cell_type=Enteroblast → affected_by → condition=mutant
    """

    __tablename__ = "evidence_edges"
    __table_args__ = (Index("ix_evidence_edges_src", "source_type", "source_id"),)
    id: str = Field(primary_key=True)
    dataset_id: str = Field(foreign_key="datasets.dataset_id", index=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    source_type: str  # "gene", "pathway", "cell_type", "finding", "hypothesis", "analysis"
    source_id: str  # entity name or ID
    relationship: str  # "belongs_to", "supports", "contradicts", "affected_by", "causes", "associated_with"
    target_type: str
    target_id: str
    confidence: float = 0.5
    evidence: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


ALL_TABLES = [
    Project, Upload, UploadFile, UploadInspection, DatasetInput, ReferenceGenome,
    MarkerFile, ProcessingPlan, ProcessingJob, JobEvent, ProcessingTaskRun,
    ProcessingSweepCandidate, ProcessingDecision, Artifact, Dataset,
    MetadataAttachment, AnalysisResource, AnalysisRun, AnalysisEvent, AnalysisCache,
    ViewerSession, GeneBag, ScientificSession, Finding, EvidenceEdge,
]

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
    stages: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    decisions: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow)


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


class Artifact(SQLModel, table=True):
    __tablename__ = "artifacts"
    artifact_id: str = Field(primary_key=True)
    project_id: str = Field(foreign_key="projects.project_id", index=True)
    processing_job_id: Optional[str] = Field(default=None, index=True)
    stage: Optional[str] = None
    kind: str
    display_name: str
    path: str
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


ALL_TABLES = [
    Project, Upload, UploadFile, UploadInspection, DatasetInput, ReferenceGenome,
    MarkerFile, ProcessingPlan, ProcessingJob, JobEvent, Artifact, Dataset, ViewerSession,
]

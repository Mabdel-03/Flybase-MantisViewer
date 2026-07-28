"""Shared enums for platform statuses and kinds (Build_Plan §5).

Kept in one place so the Pydantic models, DB models, and JSON schemas all agree.
"""

from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    """A string enum whose members serialize as their value."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return str(self.value)


class Organism(StrEnum):
    HUMAN = "human"
    MOUSE = "mouse"
    DROSOPHILA = "drosophila"
    OTHER = "other"
    UNKNOWN = "unknown"


class Assay(StrEnum):
    SINGLE_CELL_RNA = "single_cell_rna"
    SINGLE_NUCLEUS_RNA = "single_nucleus_rna"
    UNKNOWN = "unknown"


class GeneIdNamespace(StrEnum):
    SYMBOL = "symbol"
    ENSEMBL = "ensembl"
    FBGN = "fbgn"
    ENTREZ = "entrez"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class InputKind(StrEnum):
    FASTQ_BUNDLE = "fastq_bundle"
    CELLRANGER_H5 = "cellranger_h5"
    CELLBENDER_H5 = "cellbender_h5"
    H5AD_COUNTS = "h5ad_counts"
    H5AD_PROCESSED = "h5ad_processed"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class UploadStatus(StrEnum):
    CREATED = "created"
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    INSPECTED = "inspected"
    REJECTED = "rejected"
    MATERIALIZED = "materialized"


class UploadProtocol(StrEnum):
    TUS = "tus"
    MULTIPART = "multipart"
    LOCAL_PATH_DEV = "local_path_dev"


class PlanStatus(StrEnum):
    DRAFT = "draft"
    READY = "ready"
    SUBMITTED = "submitted"
    SUPERSEDED = "superseded"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_DECISION = "waiting_for_decision"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class EventLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class DatasetStatus(StrEnum):
    AVAILABLE = "available"
    ARCHIVED = "archived"
    FAILED_VALIDATION = "failed_validation"


class ViewerSessionStatus(StrEnum):
    STARTING = "starting"
    READY = "ready"
    FAILED = "failed"
    STOPPED = "stopped"
    EXPIRED = "expired"


class ViewerMode(StrEnum):
    SLEEK = "sleek"
    NATIVE = "native"
    GATEWAY_DEV = "gateway_dev"
    MINIMAL = "minimal"


class CheckpointMode(StrEnum):
    AUTO = "auto"
    AUTO_WITH_REVIEW = "auto_with_review"
    MANUAL = "manual"


class ExperienceMode(StrEnum):
    AUTOMATIC = "automatic"
    GUIDED = "guided"
    MANUAL = "manual"


class ApprovalPolicy(StrEnum):
    AUTOMATIC = "automatic"
    PAUSE = "pause"


class SelectionSource(StrEnum):
    USER = "user"
    RULES = "rules"
    AGENT = "agent"
    CATALOG_DEFAULT = "catalog_default"

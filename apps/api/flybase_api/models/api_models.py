"""API request/response models (thin wrappers over the SDK + shared schemas)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from flybase_shared.enums import ExperienceMode, SelectionSource
from flybase_shared.schemas import ProcessingSection


class CreateUploadRequest(BaseModel):
    # local_path_dev: register an existing server-side path (files already on the
    # Engaging filesystem) instead of transferring multi-GB payloads.
    local_path: str | None = None
    upload_protocol: str = "local_path_dev"


class CreateUploadResponse(BaseModel):
    upload_id: str
    upload_url: str
    protocol: str
    status: str


class ValidateMarkersRequest(BaseModel):
    path: str
    organism: str | None = None
    gene_namespace: str | None = None


class CreatePlanRequest(BaseModel):
    upload_id: str
    organism: str | None = None
    assay: str | None = None
    reference_id: str | None = None
    marker_file_id: str | None = None
    preset_id: str = "custom"
    experience_mode: ExperienceMode = ExperienceMode.AUTOMATIC
    options: dict = Field(default_factory=dict)


class UpdatePlanRequest(BaseModel):
    revision: int
    sections: list[ProcessingSection]


class ResolveProcessingDecisionRequest(BaseModel):
    option_id: str | None = None
    use_recommendation: bool = False
    selection_source: SelectionSource = SelectionSource.USER


class HealthResponse(BaseModel):
    status: str
    version: str
    checks: dict = Field(default_factory=dict)

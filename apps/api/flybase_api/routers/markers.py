"""Marker validation endpoint (Build_Plan §12.5)."""

from __future__ import annotations

from fastapi import APIRouter

from flybase_pipeline_sdk.markers import validate_marker_file
from flybase_pipeline_sdk.models import MarkerValidationReport

from ..models.api_models import ValidateMarkersRequest

router = APIRouter(prefix="/api/markers", tags=["markers"])


@router.post("/validate", response_model=MarkerValidationReport)
def validate_markers(req: ValidateMarkersRequest) -> MarkerValidationReport:
    return validate_marker_file(req.path, organism=req.organism, gene_namespace=req.gene_namespace)

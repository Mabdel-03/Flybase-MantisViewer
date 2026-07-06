"""Viewer-dataset validation — the §11.2 contract plus sidecar checks.

Reuses the SDK's ``validate_viewer_h5ad`` (the authoritative §11.2 contract) and
adds a check that the WebGL sidecar (minimal_umap/) is coherent when present, so
a dataset is only registered as viewable if both the H5AD and the fast-explorer
data are valid. anndata is imported lazily (only when a path is validated).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flybase_pipeline_sdk.ann_data_contracts import ContractReport, validate_viewer_h5ad


def validate_viewer_dataset(viewer_h5ad: str | Path, sidecar_dir: str | Path | None = None) -> ContractReport:
    """Validate the viewer H5AD (§11.2) and, if given, its sidecar."""
    report = validate_viewer_h5ad(viewer_h5ad)
    if sidecar_dir is not None:
        _check_sidecar(Path(sidecar_dir), report)
    return report


def _check_sidecar(sidecar_dir: Path, report: ContractReport) -> None:
    schema_path = sidecar_dir / "minimal_schema.json"
    if not schema_path.exists():
        report.warn(f"sidecar schema missing at {schema_path} (fast explorer unavailable)")
        return
    try:
        schema: dict[str, Any] = json.loads(schema_path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        report.fail(f"sidecar schema unreadable: {exc}")
        return
    # Every referenced binary must exist (embedding + per-field code files).
    embeddings = schema.get("embeddings", {})
    for emb in embeddings.values():
        f = emb.get("file")
        if f and not (sidecar_dir / f).exists():
            report.fail(f"sidecar embedding binary missing: {f}")
    for field in schema.get("fields", {}).values():
        cf = field.get("codeFile")
        if cf and not (sidecar_dir / cf).exists():
            report.fail(f"sidecar code file missing: {cf}")

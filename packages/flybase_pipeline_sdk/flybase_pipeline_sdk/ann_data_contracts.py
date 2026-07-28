"""AnnData output contracts (Build_Plan §11).

``validate_analysis_h5ad`` checks the analysis-grade object (§11.1) and
``validate_viewer_h5ad`` checks the viewer-grade object (§11.2). Both return a
``ContractReport`` (ok + errors + warnings) rather than raising, so the job
service can surface a clear failure. Uses only anndata/numpy — no scanpy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ContractReport:
    kind: str
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.ok = False
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def _open(adata_or_path: Any):
    import anndata as ad

    if isinstance(adata_or_path, (str, Path)):
        return ad.read_h5ad(adata_or_path)
    return adata_or_path


def validate_checkpoint(adata_or_path: Any) -> ContractReport:
    """Validate the immutable, section-to-section AnnData checkpoint contract."""
    r = ContractReport(kind="checkpoint")
    a = _open(adata_or_path)
    if a.n_obs <= 0 or a.n_vars <= 0:
        r.fail("checkpoint must contain at least one cell and one feature")
    if a.n_obs != len(set(a.obs_names)):
        r.fail("obs_names are not unique")
    if a.n_vars != len(set(a.var_names)):
        r.fail("var_names are not unique")
    if getattr(a.X, "shape", None) != (a.n_obs, a.n_vars):
        r.fail("X shape does not match checkpoint dimensions")
    return r


def validate_analysis_h5ad(adata_or_path: Any) -> ContractReport:
    """Check the §11.1 analysis contract."""
    import numpy as np

    r = ContractReport(kind="analysis")
    a = _open(adata_or_path)

    if a.n_obs != len(set(a.obs_names)):
        r.fail("obs_names are not unique")
    if a.n_vars != len(set(a.var_names)):
        r.fail("var_names are not unique")
    if "counts" not in a.layers:
        r.warn("layers['counts'] missing (raw/corrected counts recommended)")

    # X should be log-normalized (finite, non-negative, not raw huge counts).
    X = a.X
    data = X.data if hasattr(X, "data") else np.asarray(X)
    if isinstance(data, memoryview):
        data = np.asarray(data)
    if data.size and not np.all(np.isfinite(data)):
        r.fail("X contains non-finite values")

    for col in ("n_genes_by_counts", "total_counts"):
        if col not in a.obs:
            r.warn(f"obs['{col}'] missing (QC metric recommended)")
    if not any(c.startswith("leiden_res") for c in a.obs.columns):
        r.warn("no leiden_res* clustering columns")
    for col in ("cell_type", "cell_type_confidence", "cell_type_annotation_method"):
        if col not in a.obs:
            r.warn(f"obs['{col}'] missing (annotation output)")
    if "X_pca" not in a.obsm:
        r.warn("obsm['X_pca'] missing")
    if "X_umap" not in a.obsm:
        r.warn("obsm['X_umap'] missing")
    for key in ("flybase_processing", "flybase_annotation"):
        if key not in a.uns:
            r.warn(f"uns['{key}'] provenance missing")
    return r


def validate_viewer_h5ad(adata_or_path: Any) -> ContractReport:
    """Check the §11.2 viewer contract."""
    import numpy as np
    import pandas as pd

    r = ContractReport(kind="viewer")
    a = _open(adata_or_path)

    if a.n_obs != len(set(a.obs_names)):
        r.fail("obs_names are not unique")
    if a.n_vars != len(set(a.var_names)):
        r.fail("var_names are not unique")
    if a.X.shape != (a.n_obs, a.n_vars):
        r.fail(f"X shape {a.X.shape} != (n_obs, n_vars) {(a.n_obs, a.n_vars)}")

    # At least one 2-D embedding; every obsm has n_obs rows and 2 columns.
    two_d = [k for k, v in a.obsm.items() if getattr(v, "ndim", 0) == 2 and v.shape[1] == 2]
    if not two_d:
        r.fail("no 2-D embedding in obsm (viewer needs at least one)")
    for k, v in a.obsm.items():
        if v.shape[0] != a.n_obs:
            r.fail(f"obsm['{k}'] has {v.shape[0]} rows != n_obs {a.n_obs}")

    # No NaN categorical labels in display columns.
    for col in a.obs.columns:
        s = a.obs[col]
        if isinstance(s.dtype, pd.CategoricalDtype) and s.isna().any():
            r.fail(f"obs['{col}'] has NaN categorical labels")

    # Palette lengths match category counts, when present.
    for key in a.uns:
        if key.endswith("_colors"):
            base = key[: -len("_colors")]
            if base in a.obs and isinstance(a.obs[base].dtype, pd.CategoricalDtype):
                n_cat = len(a.obs[base].cat.categories)
                if len(a.uns[key]) != n_cat:
                    r.fail(f"uns['{key}'] length {len(a.uns[key])} != {n_cat} categories")

    default_color = a.uns.get("default_color")
    if default_color and default_color not in a.obs:
        r.fail(f"uns['default_color']={default_color!r} not in obs")
    default_embedding = a.uns.get("default_embedding")
    if default_embedding and default_embedding not in a.obsm:
        r.fail(f"uns['default_embedding']={default_embedding!r} not in obsm")

    if hasattr(a.X, "dtype") and a.X.dtype == np.float64:
        r.warn("X is float64; cast to float32 for viewer performance")
    return r

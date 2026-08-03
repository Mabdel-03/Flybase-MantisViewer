"""Bounded, reproducible trajectory inference for assistant investigations."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def compute_trajectory(
    h5ad_path: str,
    *,
    group_by: str,
    root_cell_type: str,
    max_cells: int = 20000,
    n_neighbors: int = 15,
) -> dict[str, Any]:
    """Compute a bounded Scanpy diffusion-map/DPT trajectory.

    The full atlas is never silently downsampled without being reported. The
    result is an exploratory trajectory summary; donor-level validation and a
    lineage-specific statistical test remain required for publication claims.
    """
    import numpy as np
    import scanpy as sc

    max_cells = max(100, min(int(max_cells), 100_000))
    n_neighbors = max(5, min(int(n_neighbors), 100))

    adata = sc.read_h5ad(h5ad_path)
    original_n = int(adata.n_obs)
    if group_by not in adata.obs:
        return {"status": "failed", "error": f"grouping column {group_by!r} is not present", "available_columns": sorted(map(str, adata.obs.columns))}
    values = adata.obs[group_by].astype(str)
    root_matches = np.flatnonzero(values.to_numpy() == root_cell_type)
    if len(root_matches) == 0:
        return {"status": "failed", "error": f"root cell type {root_cell_type!r} is not present", "available_root_cell_types": sorted(values.unique().tolist())}
    sampled = original_n > max_cells
    if sampled:
        rng = np.random.default_rng(42)
        # Keep root cells first so orientation is never lost to sampling.
        root_keep = root_matches[:min(max_cells, len(root_matches))]
        remaining_pool = np.setdiff1d(np.arange(original_n), root_keep, assume_unique=False)
        remaining = rng.choice(remaining_pool, max_cells - len(root_keep), replace=False)
        selected = np.sort(np.concatenate([root_keep, remaining]))
        adata = adata[selected].copy()
    else:
        adata = adata.copy()
    adata.obs[group_by] = adata.obs[group_by].astype(str)
    if "X_pca" not in adata.obsm:
        sc.pp.normalize_total(adata, target_sum=1e4)
        sc.pp.log1p(adata)
        try:
            sc.pp.highly_variable_genes(adata, n_top_genes=min(2000, max(100, adata.n_vars - 1)), flavor="seurat", subset=True)
        except Exception:
            pass
        sc.pp.scale(adata, max_value=10)
        sc.tl.pca(adata, n_comps=min(30, max(2, adata.n_vars - 1)), svd_solver="arpack")
    sc.pp.neighbors(adata, n_neighbors=min(max(5, n_neighbors), max(5, adata.n_obs - 1)), use_rep="X_pca")
    sc.tl.diffmap(adata)
    root_idx = int(np.flatnonzero(adata.obs[group_by].astype(str).to_numpy() == root_cell_type)[0])
    adata.uns["iroot"] = root_idx
    sc.tl.dpt(adata)
    pseudotime = np.asarray(adata.obs["dpt_pseudotime"], dtype=float)
    rows = []
    for cell_type in sorted(adata.obs[group_by].astype(str).unique()):
        mask = adata.obs[group_by].astype(str).to_numpy() == cell_type
        values_for_type = pseudotime[mask]
        rows.append({
            "cell_type": cell_type,
            "cells": int(mask.sum()),
            "mean_pseudotime": round(float(np.nanmean(values_for_type)), 5),
            "q10": round(float(np.nanquantile(values_for_type, 0.1)), 5),
            "q50": round(float(np.nanquantile(values_for_type, 0.5)), 5),
            "q90": round(float(np.nanquantile(values_for_type, 0.9)), 5),
        })
    rows.sort(key=lambda row: (row["mean_pseudotime"], row["cell_type"]))
    return {
        "status": "computed",
        "method": "Scanpy PCA → neighbors → diffusion map → diffusion pseudotime",
        "group_by": group_by,
        "root_cell_type": root_cell_type,
        "original_cells": original_n,
        "cells_analyzed": int(adata.n_obs),
        "sampled": sampled,
        "random_seed": 42,
        "ordered_cell_types": rows,
        "limitations": [
            "Trajectory topology is exploratory and depends on root choice, preprocessing, and sampled cells.",
            "Validate lineage direction and condition effects with biological replicates and lineage-specific tests.",
        ],
    }

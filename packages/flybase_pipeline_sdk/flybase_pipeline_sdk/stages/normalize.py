"""normalization_hvg_pca stage — normalize_total → log1p → HVG → PCA.

Ported from the ROSMAP ``03_integration_annotation.py`` body (batch-aware
seurat_v3 HVG on the counts layer, arpack PCA), with all knobs from the preset.
Keeps raw counts in ``layers['counts']`` and sets ``X`` to log-normalized
expression, per the §11.1 analysis contract.
"""

from __future__ import annotations

from typing import Any

from .base import StageConfig, register_stage


@register_stage("normalization_hvg_pca")
def normalization_hvg_pca(adata: Any, cfg: StageConfig) -> Any:
    import scanpy as sc

    norm = {**cfg.normalization, **{k: v for k, v in cfg.params.items() if k in {
        "target_sum", "hvg_flavor", "n_hvgs", "n_pcs", "scale"
    }}}
    if norm.get("target_sum") == "median":
        norm["target_sum"] = None
    batch_key = cfg.params.get("batch_key") or cfg.integration.get("batch_key")

    if "counts" not in adata.layers:
        adata.layers["counts"] = adata.X.copy()

    sc.pp.normalize_total(adata, target_sum=norm.get("target_sum"))
    if norm.get("log1p", True):
        sc.pp.log1p(adata)

    n_hvgs = int(norm.get("n_hvgs", 2000))
    flavor = norm.get("hvg_flavor", "seurat_v3")
    hvg_kwargs: dict[str, Any] = {"n_top_genes": n_hvgs, "flavor": flavor}
    if flavor == "seurat_v3":
        # seurat_v3 expects raw counts; run on the counts layer, batch-aware if possible.
        hvg_kwargs["layer"] = "counts"
        if batch_key and batch_key in adata.obs:
            hvg_kwargs["batch_key"] = batch_key
    sc.pp.highly_variable_genes(adata, **hvg_kwargs)

    n_pcs = int(norm.get("n_pcs", 30))
    # PCA on the HVG subset (kept in .var mask; scanpy uses use_highly_variable).
    if norm.get("scale", False):
        sc.pp.scale(adata, max_value=10)
    sc.pp.pca(adata, n_comps=min(n_pcs, adata.n_vars - 1, adata.n_obs - 1),
              svd_solver="arpack", use_highly_variable=True)

    adata.uns.setdefault("flybase_processing", {})
    adata.uns["flybase_processing"]["normalization"] = {
        "n_hvgs": n_hvgs, "hvg_flavor": flavor, "n_pcs": n_pcs,
        "batch_aware_hvg": bool(batch_key and batch_key in adata.obs),
    }
    print(f"[normalize] log-norm + {n_hvgs} HVGs ({flavor}) + PCA n_pcs={n_pcs}")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("normalization_hvg_pca"))

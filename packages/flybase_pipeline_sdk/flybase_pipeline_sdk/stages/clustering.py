"""neighbors_clustering_umap stage — neighbors → Leiden grid → UMAP.

Ported from the ROSMAP ``03_integration_annotation.py`` clustering body. Uses
``X_harmony`` when integration ran, else ``X_pca``. Runs the preset's Leiden
resolution grid, storing each as ``obs['leiden_res<r>']``, and computes UMAP.
"""

from __future__ import annotations

from typing import Any

from .base import StageConfig, register_stage


def _res_key(res: float) -> str:
    return f"leiden_res{str(res).replace('.', '_')}"


@register_stage("neighbors_clustering_umap")
def neighbors_clustering_umap(adata: Any, cfg: StageConfig) -> Any:
    import scanpy as sc

    clust = cfg.clustering
    use_rep = "X_harmony" if "X_harmony" in adata.obsm else "X_pca"
    n_neighbors = int(cfg.params.get("n_neighbors", clust.get("n_neighbors", 15)))
    metric = cfg.params.get("neighbor_metric", clust.get("neighbor_metric", "cosine"))
    sc.pp.neighbors(adata, use_rep=use_rep, n_neighbors=n_neighbors, metric=metric)

    resolutions = cfg.params.get("leiden_resolutions", clust.get("leiden_resolutions", [0.2, 0.5, 1.0]))
    if isinstance(resolutions, str):
        resolutions = [float(value) for value in resolutions.split(",")]
    for res in resolutions:
        key = _res_key(res)
        # igraph flavor is the modern, deterministic Leiden backend.
        try:
            sc.tl.leiden(adata, resolution=res, key_added=key, flavor="igraph", n_iterations=2, directed=False)
        except (TypeError, ValueError):
            sc.tl.leiden(adata, resolution=res, key_added=key)  # older scanpy fallback

    sc.tl.umap(adata, min_dist=float(cfg.params.get("umap_min_dist", clust.get("umap_min_dist", 0.15))))

    adata.uns.setdefault("flybase_processing", {})
    adata.uns["flybase_processing"]["clustering"] = {
        "use_rep": use_rep, "n_neighbors": n_neighbors, "metric": metric,
        "resolutions": list(resolutions), "resolution_keys": [_res_key(r) for r in resolutions],
    }
    print(f"[clustering] neighbors({use_rep}) + Leiden {resolutions} + UMAP")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("neighbors_clustering_umap"))

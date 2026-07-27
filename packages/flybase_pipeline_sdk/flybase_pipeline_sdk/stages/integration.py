"""batch_integration stage — Harmony on the PCA embedding.

Ported from the ROSMAP ``03_integration_annotation.py`` harmonypy call. Only runs
when a batch key is present with >1 level (§10.9); otherwise it is a no-op that
records why. Writes ``obsm['X_harmony']`` and integration provenance.
"""

from __future__ import annotations

from typing import Any

from .base import StageConfig, register_stage


@register_stage("batch_integration")
def batch_integration(adata: Any, cfg: StageConfig) -> Any:
    batch_key = cfg.params.get("batch_key") or cfg.integration.get("batch_key")
    if batch_key == "none":
        batch_key = None
    adata.uns.setdefault("flybase_processing", {})

    if not batch_key or batch_key not in adata.obs:
        adata.uns["flybase_processing"]["integration"] = {"ran": False, "reason": "no batch key"}
        print("[integration] skipped: no batch key")
        return adata
    n_levels = adata.obs[batch_key].nunique()
    if n_levels < 2:
        adata.uns["flybase_processing"]["integration"] = {
            "ran": False, "reason": f"only {n_levels} batch level(s)", "batch_key": batch_key,
        }
        print(f"[integration] skipped: only {n_levels} level(s) of '{batch_key}'")
        return adata

    # Call harmonypy directly (as the ROSMAP reference does) rather than scanpy's
    # harmony_integrate wrapper, which mis-shapes the basis on some scanpy/harmonypy
    # combos. Z_corr is (n_pcs, n_cells); transpose to (n_cells, n_pcs).
    import harmonypy as hm
    import numpy as np

    theta = cfg.params.get("harmony_theta", cfg.integration.get("harmony_theta", 2.0))
    n_pcs = adata.obsm["X_pca"].shape[1] if "X_pca" in adata.obsm else None
    try:
        ho = hm.run_harmony(adata.obsm["X_pca"], adata.obs, [batch_key], theta=theta)
        # Z_corr orientation varies across harmonypy versions; orient by n_obs.
        Z = np.asarray(ho.Z_corr)
        if Z.ndim != 2:
            raise ValueError(f"Z_corr is {Z.ndim}-D")
        if Z.shape[0] == adata.n_obs:
            harm = Z
        elif Z.shape[1] == adata.n_obs:
            harm = Z.T
        else:
            raise ValueError(f"Z_corr shape {Z.shape} matches neither axis to n_obs {adata.n_obs}")
        if n_pcs and harm.shape != (adata.n_obs, n_pcs):
            raise ValueError(f"Harmony basis {harm.shape} != ({adata.n_obs}, {n_pcs})")
    except Exception as exc:  # noqa: BLE001
        adata.uns["flybase_processing"]["integration"] = {
            "ran": False, "reason": f"Harmony failed ({type(exc).__name__}: {exc}); using X_pca",
            "batch_key": batch_key,
        }
        print(f"[integration] Harmony failed, falling back to X_pca: {exc}")
        return adata

    adata.obsm["X_harmony"] = np.ascontiguousarray(harm)
    adata.uns["flybase_processing"]["integration"] = {
        "ran": True, "method": "harmony", "batch_key": batch_key, "theta": theta, "n_levels": int(n_levels),
    }
    print(f"[integration] Harmony on '{batch_key}' ({n_levels} levels, theta={theta})")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("batch_integration"))

"""QC stage — species-agnostic metrics + percentile filtering.

``ensure_qc_metrics`` is ported verbatim in spirit from
``0 - Data Prep/workflow/stage3_integration/integrate_annotate.py`` (which already
parameterizes fly mito ``mt:`` / ribo ``RpL,RpS`` / no-hemoglobin), and the
percentile filter from the ROSMAP ``01_qc_filter.py``. Gene-role patterns come
from the preset, falling back to ``organism_qc_defaults`` — so fly data (no
``MT-`` prefix) does not silently get ``pct_counts_mt = 0``.
"""

from __future__ import annotations

from typing import Any

from ..presets import organism_qc_defaults
from .base import StageConfig, register_stage


def _resolve_gene_roles(cfg: StageConfig) -> tuple[str | None, list[str], str | None]:
    qc = {**cfg.qc, **{k: v for k, v in cfg.params.items() if k in {
        "counts_low_pct", "counts_high_pct", "genes_low_pct", "mt_pct_threshold", "min_genes_floor"
    }}}
    mito = qc.get("mito_prefix")
    ribo = qc.get("ribo_prefixes") or []
    hb = qc.get("hb_regex")
    if mito is None and cfg.organism:
        defaults = organism_qc_defaults(cfg.organism)
        mito = defaults.get("mito_prefix")
        ribo = ribo or defaults.get("ribo_prefixes", [])
        hb = hb if hb is not None else defaults.get("hb_regex")
    return mito, ribo, hb


def ensure_qc_metrics(adata: Any, cfg: StageConfig) -> None:
    import scanpy as sc

    needed = {"pct_counts_mt", "log1p_total_counts", "log1p_n_genes_by_counts"}
    if needed.issubset(set(adata.obs.columns)):
        print("[qc] metrics already present — keeping existing values.")
        return
    mito, ribo, hb = _resolve_gene_roles(cfg)
    qc_vars: list[str] = []
    if mito:
        adata.var["mt"] = adata.var_names.str.startswith(mito)
        qc_vars.append("mt")
    if ribo:
        adata.var["ribo"] = adata.var_names.str.startswith(tuple(ribo))
        qc_vars.append("ribo")
    if hb:
        adata.var["hb"] = adata.var_names.str.contains(hb, regex=True)
        qc_vars.append("hb")
    sc.pp.calculate_qc_metrics(adata, qc_vars=qc_vars, inplace=True, percent_top=[20], log1p=True)
    n_mt = int(adata.var["mt"].sum()) if "mt" in adata.var else 0
    print(f"[qc] metrics computed (mito={mito!r}, ribo={ribo}, hb={hb!r}, n_mt_genes={n_mt})")


@register_stage("qc_metrics")
def qc_metrics(adata: Any, cfg: StageConfig) -> Any:
    ensure_qc_metrics(adata, cfg)
    return adata


@register_stage("qc_filter")
def qc_filter(adata: Any, cfg: StageConfig) -> Any:
    """Percentile-based cell filtering with a transparent report (§10.5)."""
    import numpy as np

    ensure_qc_metrics(adata, cfg)
    qc = {**cfg.qc, **{k: v for k, v in cfg.params.items() if k in {
        "counts_low_pct", "counts_high_pct", "genes_low_pct", "mt_pct_threshold", "min_genes_floor"
    }}}
    n0 = adata.n_obs
    lc = np.percentile(adata.obs["log1p_total_counts"], qc.get("counts_low_pct", 2.0))
    hc = np.percentile(adata.obs["log1p_total_counts"], qc.get("counts_high_pct", 98.0))
    lg = np.percentile(adata.obs["log1p_n_genes_by_counts"], qc.get("genes_low_pct", 2.0))
    mt_thresh = qc.get("mt_pct_threshold", 20.0)
    min_genes = qc.get("min_genes_floor", 200)

    keep = (
        (adata.obs["log1p_total_counts"] >= lc)
        & (adata.obs["log1p_total_counts"] <= hc)
        & (adata.obs["log1p_n_genes_by_counts"] >= lg)
        & (adata.obs["n_genes_by_counts"] >= min_genes)
    )
    if "pct_counts_mt" in adata.obs and cfg.qc.get("mito_prefix") is not False:
        keep = keep & (adata.obs["pct_counts_mt"] <= mt_thresh)

    n_keep = int(keep.sum())
    frac_removed = 1 - n_keep / n0 if n0 else 0
    report = {
        "n_before": n0, "n_after": n_keep, "frac_removed": round(frac_removed, 4),
        "thresholds": {"counts_low": float(lc), "counts_high": float(hc),
                       "genes_low": float(lg), "mt_pct": float(mt_thresh), "min_genes": int(min_genes)},
    }
    # Never silently discard many cells (§10.5): flag if > 50% removed.
    if frac_removed > 0.5:
        report["warning"] = f"QC removed {frac_removed:.0%} of cells — review thresholds"
        print(f"[qc_filter] WARNING: {report['warning']}")

    adata = adata[keep].copy()
    adata.uns["qc_filtering"] = report
    print(f"[qc_filter] {n0} -> {n_keep} cells ({frac_removed:.1%} removed)")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("qc_filter"))

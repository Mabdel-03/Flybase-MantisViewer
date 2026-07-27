"""marker_annotation stage — cluster-level marker enrichment.

Ported from the fly ``annotate_v2.py`` (decoupler ``run_aucell`` with a
``sc.tl.score_genes`` fallback) and the ROSMAP ``run_annotation``, generalized to
any species: the marker net is built by ``markers.load_marker_net`` from a TSV/CSV
(no rpy2/RDS). Writes the §10.11 fields and never fabricates certainty —
low-confidence clusters get ``Unknown`` / ``Low-confidence <x>`` labels.

The default scorer is scanpy-native ``sc.tl.score_genes`` (no heavy/fragile
dependency), which is exactly the fly code's own fallback; decoupler
(``aucell``/``ora``) is used only when the preset requests it AND decoupler
imports cleanly, so the processing env is not pinned to a specific decoupler.
"""

from __future__ import annotations

from typing import Any

from ..markers import load_marker_net
from .base import StageConfig, register_stage

# Below this per-cluster score margin we do not assert a confident label.
_LOW_CONF_MARGIN = 0.10


def _score_scanpy(adata: Any, net_df: Any) -> Any:
    """cells×types score matrix via sc.tl.score_genes (robust, scanpy-only)."""
    import pandas as pd
    import scanpy as sc

    cols = {}
    for source, grp in net_df.groupby("source"):
        genes = [g for g in grp["target"].tolist() if g in adata.var_names]
        if not genes:
            continue
        sc.tl.score_genes(adata, genes, score_name="__s", use_raw=False)
        cols[source] = adata.obs["__s"].to_numpy().copy()
    adata.obs.drop(columns=["__s"], errors="ignore", inplace=True)
    return pd.DataFrame(cols, index=adata.obs_names)


def _score_decoupler(adata: Any, net_df: Any, method: str) -> Any:
    """cells×types activity via decoupler (optional; raises if unavailable).

    ``use_raw=False`` (score the log-normed X, not an empty .raw) and ``min_n=1``
    (do not drop compact marker panels) — the defaults assume large annotated nets.
    """
    import decoupler as dc

    if method == "aucell":
        dc.run_aucell(mat=adata, net=net_df, source="source", target="target", use_raw=False, min_n=1)
        return dc.get_acts(adata, obsm_key="aucell_estimate").to_df()
    dc.run_ora(mat=adata, net=net_df, source="source", target="target", use_raw=False, min_n=1)
    return dc.get_acts(adata, obsm_key="ora_estimate").to_df()


def _score(adata: Any, net_df: Any, method: str) -> tuple[Any, str]:
    """Return (cells×types scores, scorer_used). Prefer decoupler when requested
    and importable; otherwise fall back to scanpy score_genes."""
    if method in ("aucell", "ora"):
        try:
            return _score_decoupler(adata, net_df, method), f"decoupler_{method}"
        except Exception as exc:  # noqa: BLE001 — any import/runtime issue -> fallback
            print(f"[annotation] decoupler {method} unavailable ({type(exc).__name__}); "
                  f"falling back to score_genes")
    return _score_scanpy(adata, net_df), "score_genes"


@register_stage("marker_annotation")
def marker_annotation(adata: Any, cfg: StageConfig) -> Any:
    import numpy as np
    import pandas as pd

    ann = cfg.annotation
    marker_file = cfg.params.get("marker_file") or ann.get("marker_file")
    cluster_key = cfg.params.get("annotation_cluster_key") or cfg.clustering.get(
        "annotation_cluster_key", "leiden_res0_5"
    )
    method = cfg.params.get("annotation_method", ann.get("method", "ora"))
    confidence_threshold = float(cfg.params.get("confidence_threshold", _LOW_CONF_MARGIN))

    if not marker_file or cluster_key not in adata.obs:
        adata.obs["cell_type"] = "Unknown"
        adata.uns["flybase_annotation"] = {"ran": False, "reason": "no marker file or cluster key"}
        print(f"[annotation] skipped (marker_file={marker_file}, cluster_key={cluster_key})")
        return adata

    net = load_marker_net(marker_file, restrict_genes=set(adata.var_names))
    if not net:
        adata.obs["cell_type"] = "Unknown"
        adata.uns["flybase_annotation"] = {"ran": False, "reason": "no markers mapped to gene universe"}
        print("[annotation] no markers mapped — labeling Unknown")
        return adata
    net_df = pd.DataFrame(net)

    acts, scorer = _score(adata, net_df, method)  # cells × types
    # Cluster-mean activity, then top-1 per cluster with a confidence margin.
    acts[cluster_key] = adata.obs[cluster_key].values
    cluster_means = acts.groupby(cluster_key).mean()

    labels: dict[str, str] = {}
    confidences: dict[str, float] = {}
    for cluster, row in cluster_means.iterrows():
        ordered = row.sort_values(ascending=False)
        top_type, top_score = ordered.index[0], float(ordered.iloc[0])
        second = float(ordered.iloc[1]) if len(ordered) > 1 else 0.0
        # Confidence = how decisively the winner beats the runner-up, relative to
        # THIS cluster's own score spread (scale-invariant per cluster). Using the
        # global range instead makes one high-scoring cluster drag every other
        # cluster's confident call below threshold.
        spread = top_score - float(ordered.iloc[-1])
        conf = (top_score - second) / spread if spread > 0 else 0.0
        confidences[str(cluster)] = round(conf, 4)
        if top_score <= 0 or conf < confidence_threshold:
            labels[str(cluster)] = f"Low-confidence {top_type}"
        else:
            labels[str(cluster)] = str(top_type)

    cl = adata.obs[cluster_key].astype(str)
    adata.obs["cell_type"] = cl.map(labels).fillna("Unknown").astype("category")
    adata.obs["cell_type_confidence"] = cl.map(confidences).astype(float)
    adata.obs["cell_type_annotation_method"] = scorer
    adata.obs["annotation_cluster_key"] = cluster_key

    # Store the label table as a column-dict (homogeneous lists), NOT records:
    # anndata cannot serialize a list-of-dicts into uns/h5ad.
    adata.uns["flybase_annotation"] = {
        "ran": True, "method": scorer, "cluster_key": cluster_key,
        "n_types_in_panel": int(net_df["source"].nunique()),
        "n_markers_mapped": int(len(net_df)), "confidence_threshold": confidence_threshold,
        "cluster_label_table": {
            "cluster": list(labels),
            "cell_type": list(labels.values()),
            "confidence": [float(confidences[c]) for c in labels],
        },
    }
    n_unknown = int((adata.obs["cell_type"].astype(str).str.startswith(("Unknown", "Low-confidence"))).sum())
    print(f"[annotation] {scorer}: labeled {adata.n_obs - n_unknown}/{adata.n_obs} cells confidently "
          f"across {cluster_means.shape[0]} clusters")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("marker_annotation"))

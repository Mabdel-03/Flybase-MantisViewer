"""Build a tiny counts h5ad with real cluster structure for the e2e test.

Three synthetic cell groups, each over-expressing a distinct fly marker gene, so
Leiden finds structure and decoupler annotation has signal. Small enough to run
the full in-process chain in a couple of seconds. Requires anndata/numpy/scipy
(the processing env), so it lives beside the tests, not in the light SDK core.
"""

from __future__ import annotations

from pathlib import Path


def build_tiny_counts_h5ad(out_path: str | Path, *, n_per_group: int = 120, seed: int = 0):
    import anndata as ad
    import numpy as np
    import pandas as pd
    from scipy import sparse

    rng = np.random.default_rng(seed)
    # Genes: 3 marker sets (Neuron/Glia/Muscle) + enough background genes that a
    # cell expresses > min_genes_floor (200) under default QC, so the default
    # thresholds keep cells (a truer test than tuning QC down for the fixture).
    marker_genes = {
        "Neuron": ["elav", "nSyb", "brp"],
        "Glia": ["repo", "Gs2"],
        "Muscle": ["Mhc", "Act88F"],
    }
    bg_genes = [f"CG{i}" for i in range(293)]
    var_names = [g for gs in marker_genes.values() for g in gs] + bg_genes
    gene_idx = {g: i for i, g in enumerate(var_names)}
    n_vars = len(var_names)  # 300
    groups = list(marker_genes)
    n_obs = n_per_group * len(groups)

    # Background depth ~3/gene so a typical cell expresses well over 200 genes.
    X = rng.poisson(3.0, size=(n_obs, n_vars)).astype("float32")
    obs_group = []
    for gi, group in enumerate(groups):
        lo, hi = gi * n_per_group, (gi + 1) * n_per_group
        obs_group += [group] * n_per_group
        for g in marker_genes[group]:
            # Strong over-expression of this group's markers (dominates signal).
            X[lo:hi, gene_idx[g]] += rng.poisson(50, size=n_per_group)

    sample_id = rng.choice(["s1", "s2"], size=n_obs)
    # A mild, real batch effect on a block of background genes so Harmony has
    # something genuine to correct (and returns a well-formed basis).
    batch_block = slice(len(marker_genes) if isinstance(marker_genes, list) else 7, 60)
    X[sample_id == "s2", batch_block] += rng.poisson(4, size=(int((sample_id == "s2").sum()), 53))

    obs = pd.DataFrame(
        {"sample_id": sample_id, "true_group": obs_group},
        index=[f"cell{i}" for i in range(n_obs)],
    )
    var = pd.DataFrame(index=var_names)
    adata = ad.AnnData(X=sparse.csr_matrix(X), obs=obs, var=var)
    adata.layers["counts"] = adata.X.copy()
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(out_path)
    return out_path


if __name__ == "__main__":
    import sys

    out = sys.argv[1] if len(sys.argv) > 1 else "tiny_counts.h5ad"
    build_tiny_counts_h5ad(out)
    print(f"wrote {out}")

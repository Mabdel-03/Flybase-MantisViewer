"""Plot generation helpers for the assistant chat.

Generates matplotlib plots from H5AD data using backed-mode-safe access (subset to memory
before plotting). Returns base64-encoded PNG data URIs so the frontend can render <img> tags
directly without needing a file-serving endpoint.
"""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Agg backend so matplotlib never tries to open a GUI window
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402


def _fig_to_base64(fig: plt.Figure) -> str:
    """Render a matplotlib figure to a base64 data URI."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, bbox_inches="tight", facecolor="#0a0b0d")
    plt.close(fig)
    buf.seek(0)
    return "data:image/png;base64," + base64.b64encode(buf.read()).decode("utf-8")


def _subset_adata(h5ad_path: str, genes: list[str], group_by: str = "") -> Any:
    """Load a backed AnnData and subset only the requested genes + obs columns into memory."""
    import scanpy as sc

    adata = sc.read(h5ad_path, backed="r")
    try:
        gene_names = [str(g) for g in adata.var_names]

        # Resolve gene indices
        indices = []
        resolved_genes = []
        lower_map = {gn.lower(): gn for gn in gene_names if isinstance(gn, str)}
        for gene in genes:
            if gene in gene_names:
                indices.append(gene_names.index(gene))
                resolved_genes.append(gene)
            elif gene.lower() in lower_map:
                resolved = lower_map[gene.lower()]
                indices.append(gene_names.index(resolved))
                resolved_genes.append(resolved)

        if not indices:
            raise ValueError(f"None of the requested genes {genes} were found in the dataset")

        # Subset to memory (backed-mode safe)
        subset = adata[:, indices].to_memory()
        return subset, resolved_genes, [group_by] if group_by and group_by in adata.obs else []
    finally:
        # Release the backed file handle
        del adata


# ---------------------------------------------------------------------------
# UMAP gene expression scatter
# ---------------------------------------------------------------------------


def generate_umap_expression(
    h5ad_path: str,
    gene: str,
    embedding: str = "X_umap",
    *,
    max_cells: int = 15000,
) -> dict[str, Any]:
    """Generate a UMAP scatter plot colored by gene expression. Returns base64 PNG."""
    import scanpy as sc

    adata = sc.read(h5ad_path, backed="r")

    # Find the gene
    gene_names = [str(g) for g in adata.var_names]
    lower_map = {gn.lower(): gn for gn in gene_names if isinstance(gn, str)}
    if gene not in gene_names:
        if gene.lower() in lower_map:
            gene = lower_map[gene.lower()]
        else:
            raise ValueError(f"Gene {gene!r} not found in dataset")

    gene_idx = gene_names.index(gene)

    # Find embedding
    emb_key = None
    for key in [embedding, "X_umap", "X_tsne", "X_pca"]:
        if key in adata.obsm:
            emb_key = key
            break
    if emb_key is None:
        raise ValueError("No embedding (X_umap, X_tsne, X_pca) found in obsm")

    coords = np.asarray(adata.obsm[emb_key])

    # Sample for performance
    n_cells = coords.shape[0]
    if n_cells > max_cells:
        rng = np.random.default_rng(42)
        idx = rng.choice(n_cells, max_cells, replace=False)
        coords = coords[idx]
        expr = np.asarray(adata[idx, gene_idx].X.toarray().ravel() if hasattr(adata.X, "toarray") else adata[idx, gene_idx].X).ravel()
    else:
        expr = np.asarray(adata[:, gene_idx].X.toarray().ravel() if hasattr(adata.X, "toarray") else adata[:, gene_idx].X).ravel()

    # Plot
    fig, ax = plt.subplots(figsize=(7, 5.5))
    ax.set_facecolor("#0a0b0d")
    fig.patch.set_facecolor("#0a0b0d")

    norm = Normalize(vmin=np.percentile(expr, 1), vmax=np.percentile(expr, 99))
    scatter = ax.scatter(
        coords[:, 0], coords[:, 1],
        c=expr, cmap="magma", s=1, alpha=0.6, norm=norm, rasterized=True,
    )
    cbar = fig.colorbar(scatter, ax=ax, shrink=0.6, pad=0.02)
    cbar.set_label(gene, color="#e6e9ef", fontsize=10)
    cbar.ax.yaxis.set_tick_params(color="#9aa3b2", labelcolor="#9aa3b2")

    ax.set_title(f"{gene} — {emb_key.replace('X_', '').upper()}", color="#e6e9ef", fontsize=13, fontweight="bold")
    ax.set_xlabel(f"{emb_key.replace('X_', '')} 1", color="#9aa3b2", fontsize=9)
    ax.set_ylabel(f"{emb_key.replace('X_', '')} 2", color="#9aa3b2", fontsize=9)
    ax.tick_params(colors="#9aa3b2", labelsize=8)
    for spine in ax.spines.values():
        spine.set_color("#2a2e36")

    return {
        "image_data": _fig_to_base64(fig),
        "gene": gene,
        "embedding": emb_key,
        "n_cells": n_cells,
        "plot_type": "umap_expression",
    }


# ---------------------------------------------------------------------------
# Violin plot
# ---------------------------------------------------------------------------


def generate_violin_plot(
    h5ad_path: str,
    genes: list[str],
    group_by: str = "cell_type",
    *,
    max_genes: int = 6,
) -> dict[str, Any]:
    """Generate violin plots of gene expression grouped by a metadata column."""
    subset, resolved_genes, obs_cols = _subset_adata(h5ad_path, genes[:max_genes], group_by)

    groups = subset.obs[group_by].astype(str).unique()
    if len(groups) > 15:
        # Keep top 15 groups by frequency
        top = subset.obs[group_by].value_counts().head(15).index.tolist()
        groups = top

    n_genes = len(resolved_genes)
    fig, axes = plt.subplots(1, n_genes, figsize=(3.5 * n_genes, 5), squeeze=False)
    fig.patch.set_facecolor("#0a0b0d")

    for gi, gene in enumerate(resolved_genes):
        ax = axes[0, gi]
        ax.set_facecolor("#0a0b0d")
        gene_idx = list(subset.var_names).index(gene)
        expr = np.asarray(subset[:, gene_idx].X.toarray().ravel() if hasattr(subset.X, "toarray") else subset[:, gene_idx].X).ravel()

        plot_data = []
        positions = []
        for i, grp in enumerate(groups):
            mask = subset.obs[group_by].astype(str) == grp
            if mask.sum() > 0:
                plot_data.append(expr[mask])
                positions.append(i)

        vp = ax.violinplot(plot_data, positions=positions, showmeans=True, showmedians=False)
        for body in vp["bodies"]:
            body.set_facecolor("#62d4c6")
            body.set_alpha(0.7)
        for partname in ("cbars", "cmins", "cmaxes", "cmeans"):
            if partname in vp:
                vp[partname].set_color("#e6e9ef")

        ax.set_title(gene, color="#e6e9ef", fontsize=11, fontweight="bold")
        ax.set_xticks(positions)
        ax.set_xticklabels(groups, rotation=45, ha="right", fontsize=7, color="#9aa3b2")
        ax.tick_params(colors="#9aa3b2", labelsize=8)
        for spine in ax.spines.values():
            spine.set_color("#2a2e36")

    fig.suptitle(f"Expression grouped by {group_by}", color="#e6e9ef", fontsize=12, y=1.01)
    plt.tight_layout()

    return {
        "image_data": _fig_to_base64(fig),
        "genes": resolved_genes,
        "group_by": group_by,
        "n_groups": len(groups),
        "plot_type": "violin",
    }


# ---------------------------------------------------------------------------
# Dot plot
# ---------------------------------------------------------------------------


def generate_dotplot(
    h5ad_path: str,
    genes: list[str],
    group_by: str = "cell_type",
    *,
    max_genes: int = 12,
) -> dict[str, Any]:
    """Generate a dot plot showing mean expression (color) and pct expressing (size)."""
    subset, resolved_genes, obs_cols = _subset_adata(h5ad_path, genes[:max_genes], group_by)

    groups = sorted(subset.obs[group_by].astype(str).unique())
    if len(groups) > 20:
        groups = sorted(subset.obs[group_by].value_counts().head(20).index.tolist())

    n_genes = len(resolved_genes)
    n_groups = len(groups)

    means = np.zeros((n_groups, n_genes))
    pcts = np.zeros((n_groups, n_genes))

    for gi, gene in enumerate(resolved_genes):
        gene_idx = list(subset.var_names).index(gene)
        expr = np.asarray(subset[:, gene_idx].X.toarray().ravel() if hasattr(subset.X, "toarray") else subset[:, gene_idx].X).ravel()
        for gi2, grp in enumerate(groups):
            mask = subset.obs[group_by].astype(str) == grp
            if mask.sum() > 0:
                means[gi2, gi] = expr[mask].mean()
                pcts[gi2, gi] = (expr[mask] > 0).mean() * 100

    # Normalize means across genes for color mapping
    mean_norm = (means - means.min(axis=0)) / (means.max(axis=0) - means.min(axis=0) + 1e-8)
    mean_norm = np.nan_to_num(mean_norm, 0)

    fig, ax = plt.subplots(figsize=(max(6, n_genes * 0.7), max(5, n_groups * 0.35)))
    fig.patch.set_facecolor("#0a0b0d")
    ax.set_facecolor("#0a0b0d")

    for gi in range(n_genes):
        for ggi in range(n_groups):
            if pcts[ggi, gi] > 0:
                ax.scatter(
                    gi, ggi,
                    s=max(20, pcts[ggi, gi] * 2),
                    c=plt.cm.magma(mean_norm[ggi, gi]),
                    edgecolors="#2a2e36",
                    linewidth=0.5,
                )

    ax.set_xticks(range(n_genes))
    ax.set_xticklabels(resolved_genes, rotation=45, ha="right", fontsize=9, color="#e6e9ef")
    ax.set_yticks(range(n_groups))
    ax.set_yticklabels(groups, fontsize=9, color="#e6e9ef")
    ax.set_title(f"Dot plot by {group_by}", color="#e6e9ef", fontsize=13, fontweight="bold")
    ax.tick_params(colors="#9aa3b2")
    for spine in ax.spines.values():
        spine.set_color("#2a2e36")
    ax.grid(axis="both", color="#2a2e36", alpha=0.3, linewidth=0.5)

    plt.tight_layout()

    return {
        "image_data": _fig_to_base64(fig),
        "genes": resolved_genes,
        "group_by": group_by,
        "n_groups": n_groups,
        "plot_type": "dotplot",
    }


# ---------------------------------------------------------------------------
# Heatmap
# ---------------------------------------------------------------------------


def generate_heatmap(
    h5ad_path: str,
    genes: list[str],
    group_by: str = "cell_type",
    *,
    max_genes: int = 20,
) -> dict[str, Any]:
    """Generate a clustered heatmap of gene expression across groups."""
    subset, resolved_genes, obs_cols = _subset_adata(h5ad_path, genes[:max_genes], group_by)

    groups = sorted(subset.obs[group_by].astype(str).unique())
    if len(groups) > 25:
        groups = sorted(subset.obs[group_by].value_counts().head(25).index.tolist())

    n_genes = len(resolved_genes)
    n_groups = len(groups)

    means = np.zeros((n_groups, n_genes))
    for gi, gene in enumerate(resolved_genes):
        gene_idx = list(subset.var_names).index(gene)
        expr = np.asarray(subset[:, gene_idx].X.toarray().ravel() if hasattr(subset.X, "toarray") else subset[:, gene_idx].X).ravel()
        for gi2, grp in enumerate(groups):
            mask = subset.obs[group_by].astype(str) == grp
            if mask.sum() > 0:
                means[gi2, gi] = expr[mask].mean()

    # Z-score normalize across groups for each gene
    means_z = (means - means.mean(axis=0)) / (means.std(axis=0) + 1e-8)

    fig, ax = plt.subplots(figsize=(max(7, n_genes * 0.6), max(5, n_groups * 0.35)))
    fig.patch.set_facecolor("#0a0b0d")
    ax.set_facecolor("#0a0b0d")

    im = ax.imshow(means_z, aspect="auto", cmap="RdBu_r", interpolation="nearest")

    ax.set_xticks(range(n_genes))
    ax.set_xticklabels(resolved_genes, rotation=45, ha="right", fontsize=8, color="#e6e9ef")
    ax.set_yticks(range(n_groups))
    ax.set_yticklabels(groups, fontsize=9, color="#e6e9ef")
    ax.set_title(f"Mean expression by {group_by} (z-score)", color="#e6e9ef", fontsize=13, fontweight="bold")
    ax.tick_params(colors="#9aa3b2")

    cbar = fig.colorbar(im, ax=ax, shrink=0.7, pad=0.02)
    cbar.set_label("z-score", color="#e6e9ef", fontsize=9)
    cbar.ax.yaxis.set_tick_params(color="#9aa3b2", labelcolor="#9aa3b2")

    for spine in ax.spines.values():
        spine.set_color("#2a2e36")

    plt.tight_layout()

    return {
        "image_data": _fig_to_base64(fig),
        "genes": resolved_genes,
        "group_by": group_by,
        "n_groups": n_groups,
        "plot_type": "heatmap",
    }


# ---------------------------------------------------------------------------
# Cell type distribution (bar chart)
# ---------------------------------------------------------------------------


def generate_celltype_distribution(
    h5ad_path: str,
    group_by: str = "cell_type",
) -> dict[str, Any]:
    """Generate a bar chart of cell type distribution."""
    import scanpy as sc
    from flybase_analysis_sdk.profiling import read_obs_frame

    # Try to read just the obs column
    try:
        obs = read_obs_frame(h5ad_path, [group_by])
        counts = obs[group_by].value_counts()
    except Exception:
        adata = sc.read(h5ad_path, backed="r")
        if group_by in adata.obs:
            counts = adata.obs[group_by].value_counts()
        else:
            raise ValueError(f"Column {group_by!r} not found in obs")

    top = counts.head(20)
    other = counts.iloc[20:].sum() if len(counts) > 20 else 0

    labels = list(top.index)
    values = list(top.values)
    if other > 0:
        labels.append("Other")
        values.append(other)

    fig, ax = plt.subplots(figsize=(8, max(5, len(labels) * 0.3)))
    fig.patch.set_facecolor("#0a0b0d")
    ax.set_facecolor("#0a0b0d")

    colors = plt.cm.viridis(np.linspace(0.2, 0.9, len(labels)))
    bars = ax.barh(range(len(labels)), values, color=colors, edgecolor="#2a2e36", linewidth=0.5)

    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=9, color="#e6e9ef")
    ax.set_xlabel("Number of cells", color="#9aa3b2", fontsize=9)
    ax.set_title(f"Cell distribution by {group_by}", color="#e6e9ef", fontsize=13, fontweight="bold")
    ax.tick_params(colors="#9aa3b2")
    ax.invert_yaxis()

    for bar, val in zip(bars, values):
        ax.text(bar.get_width() + max(values) * 0.01, bar.get_y() + bar.get_height() / 2,
                f"{val:,}", va="center", fontsize=8, color="#9aa3b2")

    for spine in ax.spines.values():
        spine.set_color("#2a2e36")

    plt.tight_layout()

    return {
        "image_data": _fig_to_base64(fig),
        "group_by": group_by,
        "n_categories": len(labels),
        "total_cells": int(counts.sum()),
        "plot_type": "celltype_distribution",
    }

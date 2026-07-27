"""Heavy analysis worker.

This module is only imported by a processing/analysis environment.  The FastAPI
service writes a canonical run specification and invokes this worker in a
subprocess or Slurm job; it never imports anndata, scipy, decoupler or pySCENIC.
"""

from __future__ import annotations

import json
import os
import pickle
import platform
import shutil
import subprocess
import sys
from importlib import metadata as package_metadata
from pathlib import Path
from typing import Any

from . import __version__
from .modeling import apply_filters, build_design, field_name, model_fields
from .models import AnalysisRunSpec, AnalysisType, FieldRef
from .preflight import canonical_spec
from .profiling import _fingerprint, _infer_gene_namespace


METHOD_REFERENCE = {
    "source": "methodological workflow documented in docs/analysis.md",
    "commit": "0fe39f781aeb3b72a2acd20c9b523759d6f141c5",
    "subdirectory": "Analysis/ACE",
    "adaptation": "generic typed interfaces without cohort-specific metadata or fixed stratification assumptions",
}


def _safe(value: str) -> str:
    return (
        "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(value)).strip("_")
        or "value"
    )


def _rscript() -> str | None:
    configured = os.environ.get("FLYBASE_RSCRIPT")
    if configured:
        return shutil.which(configured) or (configured if Path(configured).is_file() else None)
    alongside_python = Path(sys.executable).with_name("Rscript")
    return str(alongside_python) if alongside_python.is_file() else shutil.which("Rscript")


def _matrix(adata, source: str | None):
    if not source or source == "X":
        return adata.X
    if source.startswith("layers/"):
        return adata.layers[source.split("/", 1)[1]]
    raise ValueError(f"unsupported count source {source!r}")


def _dense(matrix):
    import numpy as np
    from scipy import sparse

    return matrix.toarray() if sparse.issparse(matrix) else np.asarray(matrix)


def _field_name(ref: FieldRef) -> str:
    return field_name(ref)


def _prepare_metadata(adata, spec: AnalysisRunSpec, metadata_path: str | None):
    import pandas as pd

    sample_key = spec.mapping.sample_key
    refs = model_fields(spec)

    obs = adata.obs.copy()
    obs[sample_key] = obs[sample_key].astype("string")
    sample_ids = obs[sample_key].drop_duplicates().astype(str)
    frame = pd.DataFrame(index=pd.Index(sample_ids, name="sample"))
    for ref in refs:
        name = _field_name(ref)
        if ref.source == "obs":
            grouped = obs.groupby(sample_key, observed=True)[ref.column]
            if (grouped.nunique(dropna=False) > 1).any():
                raise ValueError(f"obs field {ref.column!r} is not invariant within sample")
            frame[name] = grouped.first().reindex(frame.index).values

    if any(ref.source == "metadata" for ref in refs):
        if not metadata_path or not spec.mapping.metadata_key:
            raise ValueError("model requires an attached metadata table")
        delimiter = "\t" if Path(metadata_path).suffix.lower() in {".tsv", ".txt"} else ","
        external = pd.read_csv(metadata_path, sep=delimiter)
        key = spec.mapping.metadata_key
        external[key] = external[key].astype("string")
        external = external.set_index(key)
        for ref in refs:
            if ref.source == "metadata":
                frame[_field_name(ref)] = external[ref.column].reindex(frame.index).values

    return apply_filters(frame, spec)


def _task_groups(adata, spec: AnalysisRunSpec, sample_meta):
    sample_key = spec.mapping.sample_key
    cell_type_key = spec.mapping.cell_type_key
    cell_types = spec.model.selected_cell_types or sorted(
        adata.obs[cell_type_key].dropna().astype(str).unique()
    )
    if spec.model.stratify_by:
        stratum_col = _field_name(spec.model.stratify_by)
        strata = spec.model.strata or sorted(sample_meta[stratum_col].dropna().astype(str).unique())
    else:
        stratum_col, strata = None, ["all"]
    tasks = []
    for cell_type in cell_types:
        for stratum in strata:
            samples = sample_meta.index
            if stratum_col:
                samples = sample_meta.index[sample_meta[stratum_col].astype(str) == str(stratum)]
            cell_mask = (adata.obs[cell_type_key].astype(str) == str(cell_type)) & adata.obs[
                sample_key
            ].astype(str).isin(samples)
            tasks.append((str(cell_type), str(stratum), cell_mask))
    return tasks


def _design(sample_meta, spec: AnalysisRunSpec):
    return build_design(sample_meta, spec)


def _bh(pvalues):
    """Benjamini-Hochberg adjustment with stable ordering and NaN support."""
    import numpy as np

    values = np.asarray(pvalues, dtype=float)
    adjusted = np.full(values.shape, np.nan, dtype=float)
    finite = np.isfinite(values)
    if not finite.any():
        return adjusted
    finite_values = values[finite]
    order = np.argsort(finite_values, kind="stable")
    ranked = finite_values[order]
    corrected = ranked * len(ranked) / np.arange(1, len(ranked) + 1)
    corrected = np.minimum.accumulate(corrected[::-1])[::-1]
    restored = np.empty_like(corrected)
    restored[order] = np.clip(corrected, 0, 1)
    adjusted[finite] = restored
    return adjusted


def _ols_many(values, sample_ids, sample_meta, spec: AnalysisRunSpec, feature_names):
    import numpy as np
    import pandas as pd
    from scipy.stats import t as student_t

    aligned = sample_meta.reindex([str(v) for v in sample_ids])
    complete, design, term, effect_label, _ = _design(aligned, spec)
    positions = [list(map(str, sample_ids)).index(str(index)) for index in complete.index]
    y = np.asarray(values)[positions]
    xtx_inv = np.linalg.inv(design.T @ design)
    beta = xtx_inv @ design.T @ y
    residual = y - design @ beta
    dof = max(1, design.shape[0] - design.shape[1])
    sigma2 = (residual * residual).sum(axis=0) / dof
    stderr = np.sqrt(np.maximum(0, xtx_inv[term, term] * sigma2))
    tstat = np.divide(beta[term], stderr, out=np.zeros_like(stderr), where=stderr > 0)
    pvalue = 2 * student_t.sf(np.abs(tstat), dof)
    order = np.argsort(pvalue)
    padj = np.empty_like(pvalue)
    ranked = np.minimum.accumulate(
        (pvalue[order] * len(pvalue) / np.arange(1, len(pvalue) + 1))[::-1]
    )[::-1]
    padj[order] = np.minimum(ranked, 1)
    return pd.DataFrame(
        {
            "feature": list(map(str, feature_names)),
            "effect": beta[term],
            "stderr": stderr,
            "statistic": tstat,
            "pvalue": pvalue,
            "padj": padj,
            "n_samples": len(complete),
            "contrast": effect_label,
        }
    ).sort_values("pvalue")


def _pseudobulk(adata, counts, mask, sample_key: str, min_cells: int = 1):
    import numpy as np

    samples = adata.obs.loc[mask, sample_key].astype(str)
    frequencies = samples.value_counts()
    unique = sorted(frequencies.index[frequencies >= min_cells].astype(str))
    rows = []
    subset = counts[mask]
    for sample in unique:
        local = samples.to_numpy() == sample
        summed = subset[local].sum(axis=0)
        rows.append(np.asarray(summed).ravel())
    matrix = np.vstack(rows) if rows else np.empty((0, adata.n_vars))
    return matrix, unique


def _cache_file(root: str | Path | None, cell_type: str, stratum: str, name: str) -> Path | None:
    if not root:
        return None
    return Path(root) / f"{_safe(cell_type)}_{_safe(stratum)}" / name


def _save_matrix(path: Path, matrix, rows, columns) -> None:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        matrix=np.asarray(matrix),
        rows=np.asarray(list(map(str, rows)), dtype="U"),
        columns=np.asarray(list(map(str, columns)), dtype="U"),
    )


def _load_matrix(path: Path | None):
    import numpy as np

    if path is None or not path.is_file():
        return None
    payload = np.load(path, allow_pickle=False)
    return (
        payload["matrix"],
        payload["rows"].astype(str).tolist(),
        payload["columns"].astype(str).tolist(),
    )


def _run_deg(adata, counts, spec, sample_meta, tasks, output: Path, resource, smoke: bool):
    import numpy as np
    import pandas as pd

    frames = []
    for cell_type, stratum, mask in tasks:
        cached = _load_matrix(
            _cache_file(
                (resource or {}).get("feature_cache_path"), cell_type, stratum, "pseudobulk.npz"
            )
        )
        if cached:
            pb, samples, genes = cached
            if genes != list(map(str, adata.var_names)):
                raise ValueError("cached pseudobulk genes do not match the dataset")
        else:
            pb, samples = _pseudobulk(
                adata,
                counts,
                mask,
                spec.mapping.sample_key,
                min_cells=spec.options.min_cells_per_sample,
            )
            _save_matrix(
                _cache_file(output / "cache", cell_type, stratum, "pseudobulk.npz"),
                pb,
                samples,
                adata.var_names,
            )
        if not len(samples):
            continue
        if not smoke:
            frame = _run_deseq2(
                pb, samples, adata.var_names, sample_meta, spec, output, cell_type, stratum
            )
        else:
            library = np.maximum(pb.sum(axis=1, keepdims=True), 1)
            log_cpm = np.log1p(pb / library * 1e6)
            frame = _ols_many(log_cpm, samples, sample_meta, spec, adata.var_names)
            frame["mean_expression"] = log_cpm.mean(axis=0)
        frame["cell_type"] = cell_type
        frame["stratum"] = stratum
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _run_deseq2(pb, samples, genes, sample_meta, spec, output, cell_type, stratum):
    import pandas as pd

    rscript = _rscript()
    if not rscript:
        raise RuntimeError("Rscript is required for production DEG analysis")
    task = output / "work" / f"{_safe(cell_type)}_{_safe(stratum)}"
    task.mkdir(parents=True, exist_ok=True)
    counts_path, design_path, result_path = (
        task / "counts.csv",
        task / "design.csv",
        task / "results.csv",
    )
    complete, design, _, effect_label, names = _design(sample_meta.reindex(samples), spec)
    positions = {str(sample): index for index, sample in enumerate(samples)}
    keep = [positions[str(sample)] for sample in complete.index]
    complete_samples = [str(sample) for sample in complete.index]
    pd.DataFrame(pb[keep].T, index=genes, columns=complete_samples).round().astype(int).to_csv(
        counts_path
    )
    safe_names = ["intercept", "variable", *[f"term_{i}" for i in range(2, len(names))]]
    design_frame = pd.DataFrame(design, index=complete_samples, columns=safe_names)
    design_frame.index.name = "sample"
    design_frame.to_csv(design_path)
    args = [
        rscript,
        str(Path(__file__).parent / "engines" / "deg.R"),
        str(counts_path),
        str(design_path),
        str(result_path),
        str(spec.options.min_gene_total_count),
    ]
    subprocess.run(args, check=True)
    frame = pd.read_csv(result_path).rename(
        columns={
            "gene": "feature",
            "log2FoldChange": "effect",
            "lfcSE": "stderr",
            "stat": "statistic",
        }
    )
    frame["contrast"] = effect_label
    frame["n_samples"] = len(complete)
    return frame


def _run_proportion(adata, spec, sample_meta, output: Path, resource, smoke: bool):
    import pandas as pd

    cached = _load_matrix(
        _cache_file(
            (resource or {}).get("feature_cache_path"), "all", "all", "composition_counts.npz"
        )
    )
    if cached:
        matrix, rows, columns = cached
        counts = pd.DataFrame(matrix, index=rows, columns=columns)
    else:
        counts = pd.crosstab(
            adata.obs[spec.mapping.sample_key].astype(str),
            adata.obs[spec.mapping.cell_type_key].astype(str),
        )
        _save_matrix(
            _cache_file(output / "cache", "all", "all", "composition_counts.npz"),
            counts.to_numpy(),
            counts.index,
            counts.columns,
        )
    counts = counts.reindex(sample_meta.index).fillna(0)
    if spec.model.stratify_by:
        key = _field_name(spec.model.stratify_by)
        strata = spec.model.strata or sorted(sample_meta[key].dropna().astype(str).unique())
    else:
        key, strata = None, ["all"]
    frames = []
    for stratum in strata:
        local_meta = (
            sample_meta
            if key is None
            else sample_meta.loc[sample_meta[key].astype(str) == str(stratum)]
        )
        local_counts = counts.reindex(local_meta.index)
        if not smoke:
            frame = _run_sccomp(local_counts, local_meta, spec, output, _safe(stratum))
        else:
            proportions = local_counts.div(local_counts.sum(axis=1).replace(0, 1), axis=0)
            frame = _ols_many(
                proportions.to_numpy(), proportions.index, local_meta, spec, proportions.columns
            )
            frame["mean_proportion"] = proportions.mean(axis=0).values
        frame["cell_type"] = frame["feature"]
        frame["stratum"] = stratum
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _run_sccomp(counts, sample_meta, spec, output, work_key: str):
    import pandas as pd

    rscript = _rscript()
    if not rscript:
        raise RuntimeError("Rscript is required for production proportion analysis")
    work = output / "work" / work_key
    work.mkdir(parents=True, exist_ok=True)
    long = counts.reset_index(names="sample").melt(
        id_vars="sample", var_name="cell_group", value_name="count"
    )
    complete, design, _, effect_label, names = _design(sample_meta, spec)
    safe_names = ["intercept", "variable", *[f"term_{i}" for i in range(2, len(names))]]
    meta = pd.DataFrame(design, index=complete.index, columns=safe_names).drop(columns="intercept")
    joined = long.merge(meta, left_on="sample", right_index=True)
    data_path, result_path = work / "proportions.csv", work / "sccomp_results.csv"
    joined.to_csv(data_path, index=False)
    args = [
        rscript,
        str(Path(__file__).parent / "engines" / "sccomp.R"),
        str(data_path),
        str(result_path),
        str(bool(spec.options.test_variability)).lower(),
        str(spec.options.mcmc_seed),
    ]
    subprocess.run(args, check=True)
    raw = pd.read_csv(result_path).rename(columns={"cell_group": "feature"})
    observed = counts.div(counts.sum(axis=1).replace(0, 1), axis=0).mean(axis=0).to_dict()

    def normalize_endpoint(prefix: str, endpoint: str):
        frame = raw.copy()
        aliases = {
            "effect": (f"{prefix}_effect", "effect", "estimate"),
            "pvalue": (f"{prefix}_pH0", "pvalue", "p_value", "pH0"),
            "padj": (f"{prefix}_FDR", "padj", "fdr", "q_value"),
            "lower": (f"{prefix}_lower", "lower"),
            "upper": (f"{prefix}_upper", "upper"),
        }
        for target, candidates in aliases.items():
            source = next((column for column in candidates if column in frame), None)
            if source:
                frame[target] = frame[source]
        if "pvalue" not in frame or "effect" not in frame:
            raise RuntimeError(
                f"sccomp output did not contain recognized {endpoint} effect/p-value columns"
            )
        if "padj" not in frame:
            frame["padj"] = _bh(frame["pvalue"].to_numpy())
        frame["endpoint"] = endpoint
        frame["mean_proportion"] = frame["feature"].map(observed)
        frame["contrast"] = effect_label
        frame["n_samples"] = joined["sample"].nunique()
        return frame

    frames = [normalize_endpoint("c", "composition")]
    if spec.options.test_variability:
        frames.append(normalize_endpoint("v", "variability"))
    return pd.concat(frames, ignore_index=True)


def _load_network(resource: dict[str, Any] | None):
    import pandas as pd

    if not resource or not resource.get("path"):
        raise ValueError("a compatible TF network resource is required")
    network = pd.read_csv(resource["path"], sep=None, engine="python")
    missing = {"source", "target", "weight"} - set(network.columns)
    if missing:
        raise ValueError(f"TF network is missing columns: {sorted(missing)}")
    return network


def _run_tf(adata, counts, spec, sample_meta, tasks, resource, output: Path, smoke):
    import numpy as np
    import pandas as pd

    frames = []
    network = None if smoke else _load_network(resource)
    for cell_type, stratum, mask in tasks:
        cached = _load_matrix(
            _cache_file(
                (resource or {}).get("feature_cache_path"), cell_type, stratum, "tf_activity.npz"
            )
        )
        if cached:
            activity, samples, names = cached
        else:
            pb, samples = _pseudobulk(adata, counts, mask, spec.mapping.sample_key)
            if not len(samples):
                continue
            normalized = np.log1p(pb / np.maximum(pb.sum(axis=1, keepdims=True), 1) * 1e6)
            if smoke:
                width = min(12, normalized.shape[1])
                activity = normalized[:, :width]
                names = [f"TF_{gene}" for gene in adata.var_names[:width]]
            else:
                import anndata as ad
                import decoupler as dc

                pb_ad = ad.AnnData(
                    X=normalized,
                    obs=pd.DataFrame(index=samples),
                    var=pd.DataFrame(index=adata.var_names),
                )
                dc.run_mlm(
                    pb_ad,
                    network,
                    source="source",
                    target="target",
                    weight="weight",
                    use_raw=False,
                    min_n=spec.options.min_targets,
                )
                result = pb_ad.obsm["mlm_estimate"]
                activity = result.to_numpy() if hasattr(result, "to_numpy") else np.asarray(result)
                names = (
                    list(result.columns)
                    if hasattr(result, "columns")
                    else [f"TF_{i}" for i in range(activity.shape[1])]
                )
            _save_matrix(
                _cache_file(output / "cache", cell_type, stratum, "tf_activity.npz"),
                activity,
                samples,
                names,
            )
        frame = _ols_many(activity, samples, sample_meta, spec, names)
        frame["cell_type"] = cell_type
        frame["stratum"] = stratum
        frame["source_db"] = resource.get("name", "smoke") if resource else "smoke"
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _micropool(adata, counts, mask, sample_key: str, pool_size: int):
    import numpy as np

    sample_values = adata.obs.loc[mask, sample_key].astype(str).to_numpy()
    subset = counts[mask]
    rows, donors, pool_ids = [], [], []
    for donor in sorted(set(sample_values)):
        indices = np.where(sample_values == donor)[0]
        for pool_index in range(len(indices) // pool_size):
            use = indices[pool_index * pool_size : (pool_index + 1) * pool_size]
            rows.append(np.asarray(subset[use].sum(axis=0)).ravel())
            donors.append(donor)
            pool_ids.append(f"{donor}_pool{pool_index}")
    return np.vstack(rows) if rows else np.empty((0, adata.n_vars)), donors, pool_ids


def _run_regulon(adata, counts, spec, sample_meta, tasks, resource, output: Path, smoke: bool):
    import numpy as np
    import pandas as pd

    frames = []
    for cell_type, stratum, mask in tasks:
        reusable_root = (resource or {}).get("cache_path") or (resource or {}).get(
            "feature_cache_path"
        )
        if reusable_root and not smoke:
            cached = Path(reusable_root) / f"{_safe(cell_type)}_{_safe(stratum)}" / "auc_matrix.csv"
            if not cached.exists():
                if spec.options.mode == "reuse":
                    raise ValueError(f"cached AUCell matrix is missing for {cell_type}/{stratum}")
            else:
                auc_frame = pd.read_csv(cached, index_col=0)
                donor_index = auc_frame.index.astype(str).str.replace(r"_pool\d+$", "", regex=True)
                donor_auc = auc_frame.set_axis(donor_index).groupby(level=0).mean()
                frame = _ols_many(
                    donor_auc.to_numpy(), donor_auc.index, sample_meta, spec, donor_auc.columns
                )
                frame["cell_type"] = cell_type
                frame["stratum"] = stratum
                frames.append(frame)
                continue
        if spec.options.mode == "reuse" and not smoke:
            raise ValueError("regulon reuse requires a compatible cached AUCell feature set")
        pooled, donors, pool_ids = _micropool(
            adata, counts, mask, spec.mapping.sample_key, spec.options.pool_size
        )
        if not len(pool_ids) and smoke:
            # Tiny fixtures often have fewer than 50 cells/sample; one donor pool
            # still exercises donor-level association without changing production.
            pb, unique = _pseudobulk(adata, counts, mask, spec.mapping.sample_key)
            pooled, donors, pool_ids = pb, unique, [f"{v}_pool0" for v in unique]
        if not len(pool_ids):
            continue
        expression = pooled / np.maximum(pooled.sum(axis=1, keepdims=True), 1) * 1e6
        if smoke:
            width = min(10, expression.shape[1])
            auc = np.log1p(expression[:, :width])
            names = [f"{gene}(+)" for gene in adata.var_names[:width]]
        else:
            auc, names, regulons = _pyscenic(
                expression, pool_ids, adata.var_names, resource, spec.options.num_workers
            )
            cache_dir = output / "cache" / f"{_safe(cell_type)}_{_safe(stratum)}"
            cache_dir.mkdir(parents=True, exist_ok=True)
            with (cache_dir / "regulons.pkl").open("wb") as handle:
                pickle.dump(regulons, handle)
            pd.DataFrame(auc, index=pool_ids, columns=names).to_csv(cache_dir / "auc_matrix.csv")
        pool_frame = pd.DataFrame(auc, index=donors, columns=names)
        donor_auc = pool_frame.groupby(level=0).mean()
        frame = _ols_many(donor_auc.to_numpy(), donor_auc.index, sample_meta, spec, names)
        frame["cell_type"] = cell_type
        frame["stratum"] = stratum
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _pyscenic(expression, pool_ids, gene_names, resource, workers):
    import pandas as pd
    from arboreto.algo import grnboost2
    from arboreto.utils import load_tf_names
    from ctxcore.rnkdb import FeatherRankingDatabase
    from pyscenic.aucell import aucell
    from pyscenic.prune import df2regulons, prune2df
    from pyscenic.utils import modules_from_adjacencies

    if not resource:
        raise ValueError("a cisTarget resource profile is required")
    metadata = resource.get("metadata", {})
    ranking_files = metadata.get("ranking_files", [])
    tf_list = metadata.get("tf_list")
    motif_annotation = metadata.get("motif_annotation")
    if not ranking_files or not tf_list or not motif_annotation:
        raise ValueError("cisTarget resource needs ranking_files, tf_list and motif_annotation")
    frame = pd.DataFrame(expression, index=pool_ids, columns=gene_names)
    tf_names = load_tf_names(tf_list)
    adjacencies = grnboost2(expression_data=frame, tf_names=tf_names, verbose=True)
    modules = list(modules_from_adjacencies(adjacencies, frame))
    databases = [FeatherRankingDatabase(fname=path, name=Path(path).stem) for path in ranking_files]
    enriched = prune2df(databases, modules, motif_annotation, num_workers=workers)
    regulons = df2regulons(enriched)
    auc = aucell(frame, regulons, num_workers=workers)
    return auc.to_numpy(), list(auc.columns), regulons


def _plots(results, output: Path, analysis_type: str, threshold: float) -> list[dict[str, Any]]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    if results.empty:
        return []
    plots = output / "plots"
    plots.mkdir(parents=True, exist_ok=True)
    frame = results.copy()
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(
        frame["effect"],
        -np.log10(frame["pvalue"].clip(lower=1e-300)),
        c=np.where(frame["padj"] < threshold, "#62d4c6", "#68707d"),
        s=12,
        alpha=0.8,
    )
    ax.axvline(0, color="#9aa3b2", lw=0.8)
    ax.set_xlabel("Effect")
    ax.set_ylabel("−log10(p-value)")
    ax.set_title(f"{analysis_type.replace('_', ' ').title()} overview")
    fig.tight_layout()
    png, svg, pdf = plots / "overview.png", plots / "overview.svg", plots / "overview.pdf"
    fig.savefig(png, dpi=160)
    fig.savefig(svg)
    fig.savefig(pdf)
    plt.close(fig)
    artifacts = [
        {"kind": "plot_png", "display_name": "Overview plot", "path": str(png)},
        {"kind": "plot_svg", "display_name": "Overview plot (SVG)", "path": str(svg)},
        {"kind": "plot_pdf", "display_name": "Overview plot (PDF)", "path": str(pdf)},
    ]
    if analysis_type == "cell_type_proportion" and "mean_proportion" in frame:
        composition = (
            frame.loc[frame["endpoint"] == "composition"] if "endpoint" in frame else frame
        ).drop_duplicates("feature")
        composition = composition.sort_values("mean_proportion", ascending=False).head(30)
        fig, ax = plt.subplots(figsize=(8, max(4, len(composition) * 0.28)))
        ax.barh(composition["feature"], composition["mean_proportion"], color="#62d4c6")
        ax.invert_yaxis()
        ax.set_xlabel("Observed mean proportion")
        ax.set_title("Observed composition")
        fig.tight_layout()
        comp_png, comp_svg = plots / "observed_composition.png", plots / "observed_composition.svg"
        fig.savefig(comp_png, dpi=160)
        fig.savefig(comp_svg)
        plt.close(fig)
        artifacts.extend(
            [
                {"kind": "plot_png", "display_name": "Observed composition", "path": str(comp_png)},
                {
                    "kind": "plot_svg",
                    "display_name": "Observed composition (SVG)",
                    "path": str(comp_svg),
                },
            ]
        )
        if {"lower", "upper"}.issubset(composition.columns):
            ordered = composition.sort_values("effect")
            fig, ax = plt.subplots(figsize=(8, max(4, len(ordered) * 0.28)))
            errors = np.vstack(
                [ordered["effect"] - ordered["lower"], ordered["upper"] - ordered["effect"]]
            )
            ax.errorbar(
                ordered["effect"],
                ordered["feature"],
                xerr=errors,
                fmt="o",
                color="#62d4c6",
                ecolor="#9aa3b2",
            )
            ax.axvline(0, color="#9aa3b2", lw=0.8)
            ax.set_xlabel("Composition effect")
            ax.set_title("Effects and intervals")
            fig.tight_layout()
            interval_png, interval_svg = (
                plots / "effect_intervals.png",
                plots / "effect_intervals.svg",
            )
            fig.savefig(interval_png, dpi=160)
            fig.savefig(interval_svg)
            plt.close(fig)
            artifacts.extend(
                [
                    {
                        "kind": "plot_png",
                        "display_name": "Effect intervals",
                        "path": str(interval_png),
                    },
                    {
                        "kind": "plot_svg",
                        "display_name": "Effect intervals (SVG)",
                        "path": str(interval_svg),
                    },
                ]
            )
    if "cell_type" in frame and frame["cell_type"].nunique() > 0:
        top = (
            frame.assign(abs_effect=frame["effect"].abs())
            .sort_values("abs_effect", ascending=False)
            .head(30)
        )
        pivot = top.pivot_table(
            index="feature", columns="cell_type", values="effect", aggfunc="mean"
        ).fillna(0)
        if not pivot.empty:
            fig, ax = plt.subplots(
                figsize=(max(6, pivot.shape[1] * 0.7), max(4, pivot.shape[0] * 0.28))
            )
            image = ax.imshow(pivot.to_numpy(), aspect="auto", cmap="coolwarm")
            ax.set_xticks(range(pivot.shape[1]), pivot.columns, rotation=45, ha="right")
            ax.set_yticks(range(pivot.shape[0]), pivot.index)
            ax.set_title("Top feature effects")
            fig.colorbar(image, ax=ax, label="Effect")
            fig.tight_layout()
            heat_png, heat_svg = plots / "top_features.png", plots / "top_features.svg"
            fig.savefig(heat_png, dpi=160)
            fig.savefig(heat_svg)
            plt.close(fig)
            artifacts.extend(
                [
                    {
                        "kind": "plot_png",
                        "display_name": "Top feature heatmap",
                        "path": str(heat_png),
                    },
                    {
                        "kind": "plot_svg",
                        "display_name": "Top feature heatmap (SVG)",
                        "path": str(heat_svg),
                    },
                ]
            )
    return artifacts


def _versions(analysis_type: str) -> dict[str, str]:
    requested = ["flybase-analysis-sdk", "anndata", "numpy", "pandas", "scipy", "matplotlib"]
    if analysis_type == "tf_activity":
        requested.append("decoupler")
    if analysis_type == "regulon":
        requested.extend(["pyscenic", "arboreto", "ctxcore"])
    versions = {"python": platform.python_version()}
    for package in requested:
        try:
            versions[package] = package_metadata.version(package)
        except package_metadata.PackageNotFoundError:
            versions[package] = "not-installed"
    return versions


def _resource_provenance(resource: dict[str, Any] | None) -> dict[str, Any] | None:
    if not resource or not resource.get("analysis_resource_id"):
        return None
    metadata = resource.get("metadata", {})
    return {
        key: resource.get(key)
        for key in (
            "analysis_resource_id",
            "name",
            "kind",
            "organism",
            "gene_id_namespace",
            "version",
            "sha256",
        )
    } | {
        "referenced_checksums": {
            Path(path).name: checksum for path, checksum in metadata.get("checksums", {}).items()
        }
    }


def run_analysis(
    spec: AnalysisRunSpec,
    *,
    h5ad_path: str,
    output_dir: str | Path,
    metadata_path: str | None = None,
    resource: dict[str, Any] | None = None,
    smoke: bool = False,
    task_index: int | None = None,
) -> dict[str, Any]:
    import anndata as ad

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    adata = ad.read_h5ad(h5ad_path)
    sample_meta = _prepare_metadata(adata, spec, metadata_path)
    tasks = _task_groups(adata, spec, sample_meta)
    if task_index is not None:
        if task_index < 0 or task_index >= len(tasks):
            raise ValueError(f"task index {task_index} is outside 0..{len(tasks) - 1}")
        tasks = [tasks[task_index]]
    counts = (
        _matrix(adata, spec.mapping.count_source)
        if spec.analysis_type != AnalysisType.CELL_TYPE_PROPORTION
        else None
    )

    if spec.analysis_type == AnalysisType.DEG:
        results = _run_deg(adata, counts, spec, sample_meta, tasks, output, resource, smoke)
    elif spec.analysis_type == AnalysisType.CELL_TYPE_PROPORTION:
        results = _run_proportion(adata, spec, sample_meta, output, resource, smoke)
    elif spec.analysis_type == AnalysisType.TF_ACTIVITY:
        results = _run_tf(adata, counts, spec, sample_meta, tasks, resource, output, smoke)
    else:
        results = _run_regulon(adata, counts, spec, sample_meta, tasks, resource, output, smoke)

    csv_path = output / "results.csv"
    results.to_csv(csv_path, index=False)
    artifacts = [{"kind": "results_csv", "display_name": "Results (CSV)", "path": str(csv_path)}]
    try:
        parquet_path = output / "results.parquet"
        results.to_parquet(parquet_path, index=False)
        artifacts.append(
            {
                "kind": "results_parquet",
                "display_name": "Results (Parquet)",
                "path": str(parquet_path),
            }
        )
    except (ImportError, ValueError):
        pass
    artifacts.extend(_plots(results, output, str(spec.analysis_type), spec.model.fdr_threshold))
    spec_path = output / "model-specification.json"
    spec_path.write_text(json.dumps(canonical_spec(spec), indent=2), encoding="utf-8")
    artifacts.append(
        {"kind": "model_spec", "display_name": "Model specification", "path": str(spec_path)}
    )
    summary = {
        "tested": int(len(results)),
        "significant": int((results["padj"] < spec.model.fdr_threshold).sum())
        if "padj" in results
        else 0,
        "cell_types": int(results["cell_type"].nunique()) if "cell_type" in results else 0,
        "samples": int(results["n_samples"].max())
        if "n_samples" in results and len(results)
        else 0,
    }
    manifest = {
        "manifest_version": "flybase_analysis_v1",
        "analysis_sdk_version": __version__,
        "analysis_type": str(spec.analysis_type),
        "method_reference": METHOD_REFERENCE,
        "spec": canonical_spec(spec),
        "dataset": {
            "fingerprint": _fingerprint(Path(h5ad_path)),
            "fingerprint_method": "size-mtime-edge-sha256-v1",
            "n_obs": int(adata.n_obs),
            "n_vars": int(adata.n_vars),
            "gene_id_namespace": _infer_gene_namespace(list(map(str, adata.var_names[:1000]))),
        },
        "resource": _resource_provenance(resource),
        "engine_versions": _versions(str(spec.analysis_type)),
        "execution": {
            "engine": "smoke_reference" if smoke else "production",
            "slurm_cpus_per_task": int(os.environ.get("SLURM_CPUS_PER_TASK", "1")),
            "array_task_id": task_index,
            "reused_cache_id": (resource or {}).get("feature_cache_id"),
        },
        "summary": summary,
        "result_views": [{"id": "primary", "title": "Results", "artifact": "results_csv"}],
        "artifacts": artifacts,
        "engine": "smoke_reference" if smoke else "production",
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    artifacts.append(
        {"kind": "manifest", "display_name": "Reproducibility manifest", "path": str(manifest_path)}
    )
    return manifest


def summarize_tasks(
    spec: AnalysisRunSpec, task_root: str | Path, output_dir: str | Path
) -> dict[str, Any]:
    """Combine Slurm-array task outputs into one normalized result manifest."""
    import pandas as pd

    root, output = Path(task_root), Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = sorted(root.glob("*/results.csv"))
    if not paths:
        raise ValueError(f"no task results found under {root}")
    frames = [pd.read_csv(path) for path in paths]
    results = pd.concat(frames, ignore_index=True)
    csv_path = output / "results.csv"
    results.to_csv(csv_path, index=False)
    artifacts = [{"kind": "results_csv", "display_name": "Results (CSV)", "path": str(csv_path)}]
    try:
        parquet_path = output / "results.parquet"
        results.to_parquet(parquet_path, index=False)
        artifacts.append(
            {
                "kind": "results_parquet",
                "display_name": "Results (Parquet)",
                "path": str(parquet_path),
            }
        )
    except (ImportError, ValueError):
        pass
    artifacts.extend(_plots(results, output, str(spec.analysis_type), spec.model.fdr_threshold))
    spec_path = output / "model-specification.json"
    spec_path.write_text(json.dumps(canonical_spec(spec), indent=2), encoding="utf-8")
    artifacts.append(
        {"kind": "model_spec", "display_name": "Model specification", "path": str(spec_path)}
    )
    for cache_root in sorted(root.glob("*/cache")):
        shutil.copytree(cache_root, output / "cache", dirs_exist_ok=True)
    summary = {
        "tested": int(len(results)),
        "significant": int((results["padj"] < spec.model.fdr_threshold).sum())
        if "padj" in results
        else 0,
        "cell_types": int(results["cell_type"].nunique()) if "cell_type" in results else 0,
        "samples": int(results["n_samples"].max())
        if "n_samples" in results and len(results)
        else 0,
    }
    task_manifests = [json.loads(path.read_text()) for path in sorted(root.glob("*/manifest.json"))]
    provenance = task_manifests[0] if task_manifests else {}
    manifest = {
        "manifest_version": "flybase_analysis_v1",
        "analysis_sdk_version": __version__,
        "analysis_type": str(spec.analysis_type),
        "method_reference": METHOD_REFERENCE,
        "spec": canonical_spec(spec),
        "summary": summary,
        "result_views": [{"id": "primary", "title": "Results", "artifact": "results_csv"}],
        "artifacts": artifacts,
        "engine": "production_array",
        "engine_versions": _versions(str(spec.analysis_type)),
        "execution": {
            "engine": "production_array",
            "slurm_cpus_per_task": int(os.environ.get("SLURM_CPUS_PER_TASK", "1")),
        },
        "dataset": provenance.get("dataset"),
        "resource": provenance.get("resource"),
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    artifacts.append(
        {"kind": "manifest", "display_name": "Reproducibility manifest", "path": str(manifest_path)}
    )
    return manifest

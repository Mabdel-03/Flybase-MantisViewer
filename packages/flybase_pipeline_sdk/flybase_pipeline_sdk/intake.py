"""Upload inspection — detect input files and apply the §10.1 decision tree.

Reads h5ad headers with ``h5py`` (structure only, never loads X into memory), so
inspection is fast and callable from the light API process. Distinguishes
h5ad_counts vs h5ad_processed by the presence of a 2-D embedding in ``obsm``
(Build_Plan §6.4/§6.5), and classifies 10x / CellBender H5 by their group layout.
"""

from __future__ import annotations

import re
from pathlib import Path

from flybase_shared.enums import InputKind

from .models import DetectedFile, UploadInspection

FASTQ_SUFFIXES = (".fastq.gz", ".fq.gz", ".fastq", ".fq")
H5AD_SUFFIXES = (".h5ad",)
H5_SUFFIXES = (".h5",)
MARKER_SUFFIXES = (".tsv", ".csv")


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return path.name


def _read_h5ad_header(path: Path) -> dict:
    """Return {n_obs, n_vars, obs_keys, var_keys, obsm_keys, layers, embeddings2d}.

    AnnData-on-disk layout: /X, /obs, /var, /obsm, /layers. 2-D embeddings are the
    obsm datasets whose second axis == 2 (what a viewer can plot).
    """
    import h5py

    out: dict = {"obs_keys": [], "var_keys": [], "obsm_keys": [], "layers": [], "embeddings2d": []}
    with h5py.File(path, "r") as f:
        # Shape: prefer X, fall back to obs length.
        if "X" in f:
            x = f["X"]
            if isinstance(x, h5py.Group) and "shape" in x.attrs:  # sparse
                shape = tuple(int(v) for v in x.attrs["shape"])
            elif isinstance(x, h5py.Dataset):
                shape = x.shape
            else:
                shape = (None, None)
            out["n_obs"], out["n_vars"] = (shape + (None, None))[:2]
        for grp, key in [("obs", "obs_keys"), ("var", "var_keys")]:
            if grp not in f:
                continue
            node = f[grp]
            if isinstance(node, h5py.Group):
                out[key] = [k for k in node.keys() if not k.startswith("_")]
            elif isinstance(node, h5py.Dataset) and node.dtype.names is not None:
                out[key] = [n for n in node.dtype.names if not n.startswith("_")]
        if "layers" in f and isinstance(f["layers"], h5py.Group):
            out["layers"] = list(f["layers"].keys())
        if "obsm" in f and isinstance(f["obsm"], h5py.Group):
            obsm = f["obsm"]
            out["obsm_keys"] = list(obsm.keys())
            for k in obsm.keys():
                node = obsm[k]
                shape = None
                if isinstance(node, h5py.Dataset):
                    shape = node.shape
                elif isinstance(node, h5py.Group) and "shape" in node.attrs:
                    shape = tuple(int(v) for v in node.attrs["shape"])
                if shape and len(shape) == 2 and shape[1] == 2:
                    out["embeddings2d"].append(k)
    return out


def _classify_h5(path: Path) -> tuple[str, dict]:
    """Classify a .h5 as cellranger_h5 (raw/filtered) or cellbender_h5."""
    import h5py

    detail: dict = {}
    try:
        with h5py.File(path, "r") as f:
            keys = set(f.keys())
            # CellBender writes a 'background_removed'/'matrix' layout with metadata.
            if "background_removed" in keys or (
                "matrix" in keys and "metadata" in keys
            ):
                detail["h5_kind"] = "cellbender"
                return "cellbender_h5", detail
            # 10x Cell Ranger: a top-level 'matrix' group (v3) or 'GRCh38'-style genome group (v2).
            if "matrix" in keys or any(
                isinstance(f[k], h5py.Group) and "data" in f[k] for k in keys
            ):
                detail["h5_kind"] = "cellranger"
                return "cellranger_h5", detail
    except Exception as exc:  # noqa: BLE001
        detail["error"] = str(exc)
    detail["h5_kind"] = "unknown"
    return "unknown", detail


def _sniff_file(path: Path, root: Path) -> DetectedFile:
    name = path.name.lower()
    size = path.stat().st_size if path.exists() else 0
    rel = _rel(path, root)

    if name.endswith(FASTQ_SUFFIXES):
        # R1/R2 by the Illumina _R1_/_R2_ token.
        kind = "fastq_r2" if "_r2" in name else "fastq_r1"
        return DetectedFile(relative_path=rel, kind_guess=kind, size_bytes=size)

    if name.endswith(H5AD_SUFFIXES):
        try:
            hdr = _read_h5ad_header(path)
            return DetectedFile(relative_path=rel, kind_guess="h5ad", size_bytes=size, detail=hdr)
        except Exception as exc:  # noqa: BLE001
            return DetectedFile(relative_path=rel, kind_guess="h5ad", size_bytes=size, detail={"error": str(exc)})

    if name.endswith(H5_SUFFIXES):
        kind, detail = _classify_h5(path)
        return DetectedFile(relative_path=rel, kind_guess=kind, size_bytes=size, detail=detail)

    if name.endswith(MARKER_SUFFIXES):
        # A marker file has a cell_type/gene header; a sample sheet has fastq/sample columns.
        try:
            first = path.read_text(encoding="utf-8-sig").splitlines()[0].lower()
        except Exception:  # noqa: BLE001
            first = ""
        if "cell_type" in first or ("gene" in first and "cell" in first):
            kind = "marker_file"
        elif "fastq" in first or ("sample" in first and ("r1" in first or "fastq" in first)):
            kind = "sample_sheet"
        else:
            kind = "marker_file" if "gene" in first else "unknown"
        return DetectedFile(relative_path=rel, kind_guess=kind, size_bytes=size, detail={"header": first[:200]})

    return DetectedFile(relative_path=rel, kind_guess="unknown", size_bytes=size)


def _pick_cell_type_key(obs_keys: list[str]) -> str | None:
    """Score obs columns and return the one that looks most like a cell-type label.

    Matches by substring rather than exact name so that columns like
    ``cell_type_v2``, ``free_annotation``, ``cluster_labels``,
    ``author_cell_type`` are still recognised.
    """
    best: tuple[int, str] = (0, "")
    for key in obs_keys:
        k = key.lower()
        score = 0
        if "cell" in k and ("type" in k or "annot" in k):
            score += 4
        if "annot" in k:
            score += 3
        if "cluster" in k:
            score += 3
        if "label" in k:
            score += 2
        if "ident" in k:
            score += 1
        if "class" in k:
            score += 1
        if "subclass" in k or "subtype" in k:
            score += 1
        if "population" in k or k == "pop":
            score += 1
        if "lineage" in k:
            score += 1
        if "free" in k or "manual" in k or "author" in k:
            score += 1
        if score > best[0]:
            best = (score, key)
    return best[1] if best[0] > 0 else None


def _ranked_cell_type_keys(obs_keys: list[str]) -> list[tuple[int, str]]:
    """Return all candidate cell-type columns sorted by score descending."""
    scored: list[tuple[int, str]] = []
    for key in obs_keys:
        k = key.lower()
        score = 0
        if "cell" in k and ("type" in k or "annot" in k):
            score += 4
        if "annot" in k:
            score += 3
        if "cluster" in k:
            score += 3
        if "label" in k:
            score += 2
        if "ident" in k:
            score += 1
        if "class" in k:
            score += 1
        if "subclass" in k or "subtype" in k:
            score += 1
        if "population" in k or k == "pop":
            score += 1
        if "lineage" in k:
            score += 1
        if "free" in k or "manual" in k or "author" in k:
            score += 1
        if score > 0:
            scored.append((score, key))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored


def _auto_generate_markers(
    h5ad_path: Path,
    cell_type_key: str,
    output_dir: Path,
    top_n: int = 10,
) -> Path:
    """Run rank_genes_groups on an h5ad and write a marker TSV.

    Called by ``inspect_upload`` when the upload lacks a marker file but the
    h5ad has cell-type labels in ``obs``.  Returns the path of the generated
    TSV so the caller can add it to the detected-files list.
    Groups with fewer than 2 cells are silently skipped (wilcoxon requires
    at least 2 observations per group).
    """
    import pandas as pd

    import scanpy as sc

    adata = sc.read_h5ad(str(h5ad_path))
    if cell_type_key not in adata.obs:
        raise ValueError(f"column {cell_type_key!r} not found in obs")

    counts = adata.obs[cell_type_key].value_counts()
    singletons = counts[counts < 2].index.tolist()
    if singletons:
        adata = adata[~adata.obs[cell_type_key].isin(singletons)].copy()
        if adata.n_obs == 0 or adata.obs[cell_type_key].nunique() < 2:
            raise ValueError(
                f"fewer than 2 cells per group remain after removing "
                f"groups with <2 cells ({len(singletons)} groups removed)"
            )

    sc.tl.rank_genes_groups(adata, groupby=cell_type_key, method="wilcoxon")
    result = adata.uns["rank_genes_groups"]
    groups: list[str] = list(result["names"].dtype.names)

    records: list[dict[str, object]] = []
    for group in groups:
        for i in range(min(top_n, len(result["names"][group]))):
            records.append({
                "cell_type": group,
                "gene": str(result["names"][group][i]),
                "gene_id_namespace": "symbol",
                "direction": "positive",
                "weight": round(float(result["scores"][group][i]), 4),
                "source": "auto_generated_rank_genes_groups",
            })

    df = pd.DataFrame(records)
    out = output_dir / f"{h5ad_path.stem}_auto_markers.tsv"
    df.to_csv(out, index=False, sep="\t")
    return out


def inspect_upload(upload_dir: str | Path) -> UploadInspection:
    """Detect input files and produce the §10.1 input-kind decision + warnings."""
    root = Path(upload_dir)
    report = UploadInspection(upload_dir=str(root))
    if not root.exists():
        report.errors.append(f"upload dir not found: {root}")
        return report

    if root.is_file():
        files = [root]
    else:
        files = [p for p in root.rglob("*") if p.is_file()]
    report.detected_files = [_sniff_file(p, root) for p in files]
    kinds = {f.kind_guess for f in report.detected_files}

    fastqs = [f for f in report.detected_files if f.kind_guess.startswith("fastq")]
    h5ads = [f for f in report.detected_files if f.kind_guess == "h5ad"]
    cr_h5 = [f for f in report.detected_files if f.kind_guess == "cellranger_h5"]
    cb_h5 = [f for f in report.detected_files if f.kind_guess == "cellbender_h5"]
    markers = [f for f in report.detected_files if f.kind_guess == "marker_file"]

    # §10.1 decision tree.
    if fastqs:
        report.input_kind = InputKind.FASTQ_BUNDLE
        report.needs_cellranger = True
        report.needs_cellbender = True  # default on for raw FASTQ; overrideable
        report.requires_user_fields = ["organism", "assay", "reference_id", "marker_file_id", "sample_sheet"]
        if not any(f.kind_guess == "sample_sheet" for f in report.detected_files):
            report.warnings.append("no sample sheet detected; sample↔FASTQ mapping must be provided")
        report.warnings.append(
            "External-tool availability and versions will be checked before this FASTQ plan is created"
        )
        unsupported_tokens = {"vdj", "atac", "multiome", "arc", "flex", "fixed_rna"}
        input_labels = " ".join(file.relative_path.lower() for file in report.detected_files)
        label_tokens = set(re.split(r"[^a-z0-9]+", input_labels.replace("_", " ")))
        detected_unsupported = sorted(token for token in unsupported_tokens if token in label_tokens)
        if {"fixed", "rna"} <= label_tokens:
            detected_unsupported.append("fixed_rna")
        if detected_unsupported:
            report.errors.append(
                "this processing release supports GEX single-cell/snRNA FASTQs only; "
                f"unsupported library indicator(s): {', '.join(detected_unsupported)}"
            )
    elif cr_h5:
        report.input_kind = InputKind.CELLRANGER_H5
        report.needs_cellranger = False
        # raw_feature_bc_matrix carries empty droplets -> CellBender possible; filtered-only -> skip.
        raw = any("raw" in f.relative_path.lower() for f in cr_h5)
        report.needs_cellbender = raw
        if not raw:
            report.warnings.append("filtered Cell Ranger H5 only; CellBender skipped by default (no empty droplets)")
        report.requires_user_fields = ["organism", "assay", "reference_id", "marker_file_id"]
    elif cb_h5:
        report.input_kind = InputKind.CELLBENDER_H5
        report.needs_cellranger = False
        report.needs_cellbender = False
        report.requires_user_fields = ["organism", "assay", "reference_id", "marker_file_id"]
    elif h5ads:
        h = h5ads[0]
        d = h.detail
        report.n_obs = d.get("n_obs")
        report.n_vars = d.get("n_vars")
        report.embeddings = d.get("embeddings2d", [])
        report.count_layer_candidates = ["X", *[f"layers/{lyr}" for lyr in d.get("layers", [])]]
        if d.get("embeddings2d"):
            report.input_kind = InputKind.H5AD_PROCESSED
            report.needs_processing = False
            report.requires_user_fields = ["organism", "marker_file_id"]
            report.warnings.append(
                f"processed embedding(s) present ({', '.join(d['embeddings2d'])}); "
                "processing skipped — annotation/viewer-prep only"
            )
        else:
            report.input_kind = InputKind.H5AD_COUNTS
            report.requires_user_fields = ["organism", "assay", "reference_id", "marker_file_id", "count_layer"]
        if len(h5ads) > 1:
            report.warnings.append(f"{len(h5ads)} h5ad files found; inspecting the first ({h.relative_path})")
    else:
        report.errors.append(
            f"no recognized input (fastq/h5/h5ad) found; detected kinds: {sorted(kinds)}"
        )

    # §10.1a auto-generate markers from h5ad cell-type labels when missing.
    if not markers and report.input_kind == InputKind.H5AD_PROCESSED and h5ads:
        h = h5ads[0]
        h5ad_path = root if root.is_file() else root / str(h.relative_path)
        output_dir = root.parent if root.is_file() else root
        obs_keys = h.detail.get("obs_keys", [])
        for _score, cell_type_key in _ranked_cell_type_keys(obs_keys):
            try:
                marker_path = _auto_generate_markers(
                    h5ad_path, cell_type_key, output_dir
                )
                mf = _sniff_file(marker_path, root)
                report.detected_files.append(mf)
                markers.append(mf)
                report.requires_user_fields = [
                    f for f in report.requires_user_fields if f != "marker_file_id"
                ]
                report.warnings.append(
                    f"auto-generated marker file from obs column '{cell_type_key}'"
                )
                break
            except Exception as exc:
                report.warnings.append(
                    f"could not auto-generate markers from '{cell_type_key}': {exc}"
                )

    if not markers and report.input_kind is not InputKind.UNKNOWN:
        report.warnings.append("no marker file detected in upload; one must be supplied for annotation")
    return report

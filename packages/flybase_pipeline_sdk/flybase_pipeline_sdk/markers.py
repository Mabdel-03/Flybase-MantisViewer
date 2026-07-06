"""Marker-file contract (Build_Plan §7) + generic marker-net loader.

Replaces ROSMAP's ``readRDS``-via-rpy2 marker loader (03_integration_annotation.py)
with the simple TSV/CSV format from §7.1, and generalizes the fly-specific
``parse_marker_csv`` (0 - Data Prep/workflow/stage5_annotation/annotate_v2.py) into
a species-neutral ``source/target/weight`` net that feeds ``decoupler``.

Validation uses only the stdlib ``csv`` module so it stays importable from the
light API process (no pandas). The heavy ``load_marker_net`` (which produces the
DataFrame decoupler consumes) lives here too but is called only inside stage
bodies where pandas is present.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from flybase_shared.enums import GeneIdNamespace, Organism

from .models import MarkerRowError, MarkerValidationReport

REQUIRED_COLUMNS = ["cell_type", "gene"]
RECOMMENDED_COLUMNS = [
    "gene_id_namespace", "direction", "weight", "organism", "tissue_context", "source", "notes",
]
ALLOWED_DIRECTIONS = {"positive", "negative", "unknown"}
DEFAULT_DIRECTION = "positive"
DEFAULT_WEIGHT = 1.0

# Cell-type labels must be safe display strings (no control chars, no leading '='
# which spreadsheets treat as a formula — §7.2 "no formulas in exported reports").
_UNSAFE_LABEL = re.compile(r"^[=+\-@]|[\x00-\x1f]")


def _sniff_reader(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Return (rows, header) for a TSV or CSV, delimiter auto-detected."""
    text = Path(path).read_text(encoding="utf-8-sig")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = "\t" if "\t" in sample.splitlines()[0] else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    header = [h.strip() for h in (reader.fieldnames or [])]
    rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]
    return rows, header


def validate_marker_file(
    path: str | Path,
    organism: str | None = None,
    gene_namespace: str | None = None,
) -> MarkerValidationReport:
    """Validate a marker file against the §7 contract and summarize it."""
    path = Path(path)
    report = MarkerValidationReport(path=str(path))
    if not path.exists():
        report.row_errors.append(MarkerRowError(row=0, problem=f"file not found: {path}"))
        return report

    try:
        rows, header = _sniff_reader(path)
    except Exception as exc:  # noqa: BLE001
        report.row_errors.append(MarkerRowError(row=0, problem=f"could not parse as CSV/TSV: {exc}"))
        return report

    report.columns = header
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        report.row_errors.append(MarkerRowError(row=0, problem=f"missing required column(s): {missing}"))
        return report

    seen: set[tuple[str, str]] = set()
    cell_types: dict[str, None] = {}
    file_organisms: set[str] = set()
    file_namespaces: set[str] = set()
    n_duplicates = 0

    for i, row in enumerate(rows, start=1):  # 1-based, header is row 0
        ct = row.get("cell_type", "")
        gene = row.get("gene", "")
        if not ct:
            report.row_errors.append(MarkerRowError(row=i, problem="empty cell_type"))
            continue
        if not gene:
            report.row_errors.append(MarkerRowError(row=i, problem="empty gene"))
            continue
        if _UNSAFE_LABEL.search(ct):
            report.row_errors.append(MarkerRowError(row=i, problem=f"unsafe cell_type label: {ct!r}"))
            continue
        direction = (row.get("direction") or DEFAULT_DIRECTION).lower()
        if direction not in ALLOWED_DIRECTIONS:
            report.row_errors.append(
                MarkerRowError(row=i, problem=f"invalid direction {direction!r} (allowed: {sorted(ALLOWED_DIRECTIONS)})")
            )
            continue
        if row.get("weight"):
            try:
                float(row["weight"])
            except ValueError:
                report.row_errors.append(MarkerRowError(row=i, problem=f"non-numeric weight {row['weight']!r}"))
                continue
        if row.get("organism"):
            file_organisms.add(row["organism"].lower())
        if row.get("gene_id_namespace"):
            file_namespaces.add(row["gene_id_namespace"].lower())

        key = (ct, gene)
        if key in seen:
            n_duplicates += 1
            continue
        seen.add(key)
        cell_types.setdefault(ct, None)

    report.n_markers = len(seen)
    report.n_cell_types = len(cell_types)
    report.cell_types = list(cell_types)
    if n_duplicates:
        report.warnings.append(f"deduplicated {n_duplicates} duplicate (cell_type, gene) row(s)")

    # Organism resolution: run-level arg > file-level column > unknown.
    resolved_org = (organism or (next(iter(file_organisms)) if len(file_organisms) == 1 else None) or "unknown")
    try:
        report.organism = Organism(resolved_org)
    except ValueError:
        report.organism = Organism.UNKNOWN
        report.warnings.append(f"unrecognized organism {resolved_org!r}")
    if len(file_organisms) > 1:
        report.warnings.append(f"file mixes organisms: {sorted(file_organisms)}")

    resolved_ns = (gene_namespace or (next(iter(file_namespaces)) if len(file_namespaces) == 1 else None) or "symbol")
    try:
        report.gene_id_namespace = GeneIdNamespace(resolved_ns)
    except ValueError:
        report.gene_id_namespace = GeneIdNamespace.SYMBOL
        report.warnings.append(f"unrecognized gene_id_namespace {resolved_ns!r}; assuming symbol")

    report.valid = not report.row_errors and report.n_markers > 0
    if report.n_markers == 0 and not report.row_errors:
        report.row_errors.append(MarkerRowError(row=0, problem="no valid marker rows"))
    return report


def load_marker_net(
    path: str | Path,
    *,
    restrict_genes: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build the ``source/target/weight`` marker net decoupler consumes.

    Generic version of the fly ``parse_marker_csv`` — no tier columns, no atlas
    aliases (those become preset-specific loaders later). ``restrict_genes``, when
    given, keeps only markers whose gene is in the dataset gene universe.
    Returns a list of ``{"source": cell_type, "target": gene, "weight": w}``.
    """
    rows, header = _sniff_reader(Path(path))
    if not {"cell_type", "gene"} <= set(header):
        raise ValueError(f"marker file missing required columns; have {header}")
    best: dict[tuple[str, str], float] = {}
    for row in rows:
        ct, gene = row.get("cell_type", ""), row.get("gene", "")
        if not ct or not gene:
            continue
        if restrict_genes is not None and gene not in restrict_genes:
            continue
        direction = (row.get("direction") or DEFAULT_DIRECTION).lower()
        if direction == "negative":
            continue  # positive-marker net for enrichment scoring
        try:
            weight = float(row["weight"]) if row.get("weight") else DEFAULT_WEIGHT
        except ValueError:
            weight = DEFAULT_WEIGHT
        key = (ct, gene)
        best[key] = max(best.get(key, 0.0), weight)
    return [{"source": s, "target": g, "weight": w} for (s, g), w in best.items()]

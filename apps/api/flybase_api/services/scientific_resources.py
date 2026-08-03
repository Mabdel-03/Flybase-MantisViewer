"""Load versioned gene-set and ligand/receptor resources safely.

Resources are optional, project-scoped or global, and never downloaded during
an assistant turn. The analysis result includes the resource identity so a
scientist can reproduce exactly which vocabulary was used.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from ..models.db_models import AnalysisResource, Dataset


def organism_aliases(organism: str | None) -> set[str]:
    """Return stable aliases used by common resource catalogs."""
    normalized = (organism or "").casefold().replace("_", "").replace("-", "").replace(".", "").replace(" ", "")
    aliases = {normalized, "any", "all", ""}
    if normalized in {"drosophila", "drosophilamelanogaster", "dmelanogaster", "dm6", "fly"}:
        aliases.update({"drosophila", "drosophilamelanogaster", "dmelanogaster", "dm6", "fly"})
    if normalized in {"human", "homo sapiens", "homosapiens", "grch38", "hg38"}:
        aliases.update({"human", "homosapiens", "grch38", "hg38"})
    if normalized in {"mouse", "mus musculus", "musmusculus", "mm10", "grcm39"}:
        aliases.update({"mouse", "musmusculus", "mm10", "grcm39"})
    return aliases


def organism_matches(resource_organism: str | None, dataset_organism: str | None) -> bool:
    """Match organism labels without requiring an exact naming convention."""
    resource = (resource_organism or "").casefold().replace("_", "").replace("-", "").replace(".", "").replace(" ", "")
    return resource in organism_aliases(dataset_organism)


def _candidate_resources(session: Session, project_id: str, organism: str, kinds: set[str]) -> list[AnalysisResource]:
    rows = session.exec(
        select(AnalysisResource).where(
            AnalysisResource.status == "available",
            AnalysisResource.kind.in_(kinds),
            (AnalysisResource.project_id == None) | (AnalysisResource.project_id == project_id),  # noqa: E711
        ).order_by(AnalysisResource.created_at.desc())
    ).all()
    return [row for row in rows if organism_matches(row.organism, organism)]


def _resource_info(row: AnalysisResource) -> dict[str, Any]:
    return {
        "analysis_resource_id": row.analysis_resource_id,
        "name": row.name,
        "kind": row.kind,
        "organism": row.organism,
        "version": row.version,
        "sha256": row.sha256,
    }


def load_gene_sets(session: Session, dataset: Dataset, project_id: str, resource_id: str = "") -> tuple[dict[str, set[str]], dict[str, Any] | None]:
    rows = _candidate_resources(session, project_id, dataset.organism, {"gene_sets", "gene_set", "pathway", "go"})
    if resource_id:
        rows = [row for row in rows if row.analysis_resource_id == resource_id]
    if not rows:
        return {}, None
    row = rows[0]
    path = Path(row.path)
    if not path.is_file():
        return {}, {**_resource_info(row), "error": "registered resource path is missing"}
    sets: dict[str, set[str]] = {}
    try:
        if path.suffix.casefold() == ".gmt":
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                fields = line.rstrip("\n").split("\t")
                if len(fields) >= 3:
                    sets[fields[0]] = {gene.strip() for gene in fields[2:] if gene.strip()}
        elif path.suffix.casefold() == ".json":
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload = payload.get("gene_sets", payload) if isinstance(payload, dict) else {}
            for name, genes in payload.items():
                if isinstance(genes, list):
                    sets[str(name)] = {str(gene).strip() for gene in genes if str(gene).strip()}
        else:
            with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                sample = handle.read(4096)
                handle.seek(0)
                dialect = csv.Sniffer().sniff(sample, delimiters="\t,;")
                rows_data = list(csv.DictReader(handle, dialect=dialect))
            for item in rows_data:
                name = item.get("set") or item.get("gene_set") or item.get("pathway") or item.get("term") or item.get("name")
                gene = item.get("gene") or item.get("symbol") or item.get("feature") or item.get("gene_id")
                if name and gene:
                    sets.setdefault(str(name), set()).add(str(gene).strip())
    except (OSError, ValueError, csv.Error, json.JSONDecodeError) as exc:
        return {}, {**_resource_info(row), "error": f"could not parse resource: {exc}"}
    return {name: genes for name, genes in sets.items() if genes}, {**_resource_info(row), "set_count": len(sets)}


def load_interactions(session: Session, dataset: Dataset, project_id: str, resource_id: str = "") -> tuple[list[dict[str, str]], dict[str, Any] | None]:
    rows = _candidate_resources(session, project_id, dataset.organism, {"ligand_receptor", "ligand-receptor", "cell_communication"})
    if resource_id:
        rows = [row for row in rows if row.analysis_resource_id == resource_id]
    if not rows:
        return [], None
    row = rows[0]
    path = Path(row.path)
    if not path.is_file():
        return [], {**_resource_info(row), "error": "registered resource path is missing"}
    interactions: list[dict[str, str]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            sample = handle.read(4096)
            handle.seek(0)
            dialect = csv.Sniffer().sniff(sample, delimiters="\t,;")
            for item in csv.DictReader(handle, dialect=dialect):
                ligand = item.get("ligand") or item.get("source") or item.get("sender")
                receptor = item.get("receptor") or item.get("target") or item.get("receiver")
                if ligand and receptor:
                    interactions.append({"ligand": str(ligand).strip(), "receptor": str(receptor).strip()})
    except (OSError, csv.Error) as exc:
        return [], {**_resource_info(row), "error": f"could not parse resource: {exc}"}
    return interactions, {**_resource_info(row), "interaction_count": len(interactions)}

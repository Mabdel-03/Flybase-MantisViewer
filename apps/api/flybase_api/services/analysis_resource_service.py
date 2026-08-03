"""Versioned, immutable analysis resource registration."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import UploadFile
from sqlmodel import Session

from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..models.db_models import AnalysisResource


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._") or "resource.tsv"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_resource(
    session: Session,
    *,
    project_id: str,
    name: str,
    kind: str,
    organism: str,
    version: str,
    gene_id_namespace: str,
    upload: UploadFile | None = None,
    local_path: str | None = None,
    global_resource: bool = False,
    metadata: dict | None = None,
    expected_sha256: str | None = None,
) -> AnalysisResource:
    if bool(upload) == bool(local_path):
        raise ValueError("provide exactly one uploaded file or local_path")
    resource_id = new_id("analysis_resource")
    destination_dir = (
        data_root()
        / "analysis_resources"
        / ("global" if global_resource else project_id)
        / resource_id
    )
    destination_dir.mkdir(parents=True, exist_ok=False)
    if upload:
        destination = destination_dir / _safe(upload.filename or "resource.tsv")
        with destination.open("wb") as handle:
            shutil.copyfileobj(upload.file, handle)
    else:
        source = Path(local_path or "").expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"resource not found: {source}")
        destination = destination_dir / _safe(source.name)
        shutil.copy2(source, destination)
    resource_sha256 = _sha(destination)
    if expected_sha256 and expected_sha256 != resource_sha256:
        shutil.rmtree(destination_dir, ignore_errors=True)
        raise ValueError("resource checksum does not match expected_sha256")
    resource_metadata = dict(metadata or {})
    try:
        if kind == "tf_network":
            import pandas as pd

            frame = pd.read_csv(destination, sep=None, engine="python")
            missing = {"source", "target", "weight"} - set(frame.columns)
            if missing:
                raise ValueError(f"TF network is missing columns: {', '.join(sorted(missing))}")
            resource_metadata.update(
                {"edge_count": len(frame), "tf_count": int(frame["source"].nunique())}
            )
        elif kind == "cistarget":
            if destination.suffix.lower() == ".json":
                document = json.loads(destination.read_text(encoding="utf-8"))
                resource_metadata = {**document, **resource_metadata}
            required = {"ranking_files", "tf_list", "motif_annotation"}
            missing = required - set(resource_metadata)
            if missing:
                raise ValueError(f"cisTarget manifest is missing: {', '.join(sorted(missing))}")
            ranking_files = resource_metadata["ranking_files"]
            if not isinstance(ranking_files, list) or not ranking_files:
                raise ValueError("cisTarget ranking_files must be a nonempty list")
            referenced = [
                *ranking_files,
                resource_metadata["tf_list"],
                resource_metadata["motif_annotation"],
            ]
            normalized, checksums = [], {}
            declared = resource_metadata.get("checksums", {})
            for raw in referenced:
                path = Path(raw).expanduser().resolve()
                if not path.is_file():
                    raise ValueError(f"cisTarget resource file not found: {path}")
                checksum = _sha(path)
                expected = declared.get(str(path)) or declared.get(str(raw))
                if expected and expected != checksum:
                    raise ValueError(f"checksum mismatch for cisTarget resource: {path.name}")
                normalized.append(str(path))
                checksums[str(path)] = checksum
            resource_metadata["ranking_files"] = normalized[: len(ranking_files)]
            resource_metadata["tf_list"] = normalized[-2]
            resource_metadata["motif_annotation"] = normalized[-1]
            resource_metadata["checksums"] = checksums
        elif kind in {"gene_sets", "gene_set", "pathway", "go", "ligand_receptor", "ligand-receptor", "cell_communication"}:
            import pandas as pd

            if kind in {"gene_sets", "gene_set", "pathway", "go"}:
                if destination.suffix.lower() == ".gmt":
                    rows = [line.split("\t") for line in destination.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
                    if not any(len(row) >= 3 and row[0].strip() and any(item.strip() for item in row[2:]) for row in rows):
                        raise ValueError("GMT gene-set resource must contain set name, description, and at least one gene per line")
                    resource_metadata.update({"set_count": sum(1 for row in rows if len(row) >= 3), "row_count": sum(max(0, len(row) - 2) for row in rows)})
                elif destination.suffix.lower() == ".json":
                    document = json.loads(destination.read_text(encoding="utf-8"))
                    document = document.get("gene_sets", document) if isinstance(document, dict) else {}
                    if not isinstance(document, dict) or not any(isinstance(genes, list) and genes for genes in document.values()):
                        raise ValueError("JSON gene-set resource must map set names to non-empty gene arrays")
                    resource_metadata.update({"set_count": len(document), "row_count": sum(len(genes) for genes in document.values() if isinstance(genes, list))})
                else:
                    frame = pd.read_csv(destination, sep=None, engine="python")
                    columns = {str(column).casefold() for column in frame.columns}
                    if not (({"set", "gene"} <= columns) or ({"gene_set", "gene"} <= columns) or ({"pathway", "gene"} <= columns) or ({"term", "gene"} <= columns)):
                        raise ValueError("gene-set resource needs set/gene, gene_set/gene, pathway/gene, or term/gene columns")
                    resource_metadata.update({"set_count": int(frame.iloc[:, 0].nunique()), "row_count": len(frame)})
            else:
                frame = pd.read_csv(destination, sep=None, engine="python")
                columns = {str(column).casefold() for column in frame.columns}
                if not (({"ligand", "receptor"} <= columns) or ({"source", "target"} <= columns)):
                    raise ValueError("ligand-receptor resource needs ligand/receptor or source/target columns")
                resource_metadata.update({"interaction_count": len(frame)})
        else:
            raise ValueError("unsupported analysis resource kind")
    except Exception:
        shutil.rmtree(destination_dir, ignore_errors=True)
        raise
    row = AnalysisResource(
        analysis_resource_id=resource_id,
        project_id=None if global_resource else project_id,
        name=name,
        kind=kind,
        organism=organism,
        gene_id_namespace=gene_id_namespace,
        version=version,
        path=str(destination),
        sha256=resource_sha256,
        metadata_json=resource_metadata,
        status="available",
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row

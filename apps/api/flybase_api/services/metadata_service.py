"""Immutable donor-metadata attachments for registered datasets."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import UploadFile
from sqlmodel import Session, select

from flybase_analysis_sdk.profiling import profile_metadata
from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..models.db_models import Dataset, MetadataAttachment


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._")
    return cleaned or "metadata.csv"


def public_payload(row: MetadataAttachment) -> dict:
    return {
        "metadata_attachment_id": row.metadata_attachment_id,
        "dataset_id": row.dataset_id,
        "display_name": row.display_name,
        "key_column": row.key_column,
        "profile": {key: value for key, value in row.profile.items() if key != "path"},
        "created_at": row.created_at,
    }


def create_attachment(
    session: Session,
    *,
    dataset: Dataset,
    project_id: str,
    user_id: str,
    key_column: str,
    upload: UploadFile | None = None,
    local_path: str | None = None,
) -> MetadataAttachment:
    if bool(upload) == bool(local_path):
        raise ValueError("provide exactly one uploaded file or local_path")
    attachment_id = new_id("metadata_attachment")
    directory = data_root() / "metadata" / project_id / dataset.dataset_id / attachment_id
    directory.mkdir(parents=True, exist_ok=False)
    if upload:
        name = _safe_name(upload.filename or "metadata.csv")
        destination = directory / name
        with destination.open("wb") as handle:
            shutil.copyfileobj(upload.file, handle)
    else:
        source = Path(local_path or "").expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"metadata file not found: {source}")
        if source.suffix.lower() not in {".csv", ".tsv", ".txt"}:
            raise ValueError("metadata must be CSV or TSV")
        destination = directory / _safe_name(source.name)
        shutil.copy2(source, destination)
    try:
        profile = profile_metadata(destination, key_column)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    row = MetadataAttachment(
        metadata_attachment_id=attachment_id,
        dataset_id=dataset.dataset_id,
        project_id=project_id,
        created_by=user_id,
        display_name=destination.name,
        path=str(destination),
        key_column=key_column,
        profile=profile,
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def list_attachments(
    session: Session, dataset_id: str, project_id: str
) -> list[MetadataAttachment]:
    return list(
        session.exec(
            select(MetadataAttachment)
            .where(
                MetadataAttachment.dataset_id == dataset_id,
                MetadataAttachment.project_id == project_id,
            )
            .order_by(MetadataAttachment.created_at.desc())
        ).all()
    )

"""Upload intake — MVP local_path_dev protocol + safe materialization.

For the Engaging demo, multi-GB inputs already live on the cluster filesystem, so
the default protocol registers an existing server-side path (path-traversal- and
symlink-guarded) rather than transferring bytes. The tus/chunked adapters plug in
behind the same ``Upload.upload_protocol`` seam later.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session

from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..models.db_models import Upload, UploadFile


def _uploads_root() -> Path:
    return data_root() / "uploads"


def register_local_path(session: Session, *, project_id: str, user_id: str, local_path: str) -> Upload:
    """Register an existing directory (or file) as an immutable upload.

    Rejects path traversal and symlinks escaping the resolved target (§18.4). Does
    not copy bytes — records the files in place. The source is treated as
    immutable; downstream stages only ever read it.
    """
    src = Path(local_path).expanduser()
    if not src.is_absolute():
        raise ValueError("local_path must be absolute")
    src = src.resolve()
    if not src.exists():
        raise FileNotFoundError(f"local_path does not exist: {src}")

    upload = Upload(
        upload_id=new_id("upload"),
        project_id=project_id,
        created_by=user_id,
        status="uploaded",
        upload_protocol="local_path_dev",
        source_root=str(src),
        created_at=datetime.now(timezone.utc),
    )
    files = list(src.rglob("*")) if src.is_dir() else [src]
    total = 0
    count = 0
    for f in files:
        if not f.is_file():
            continue
        # Guard: no symlink escaping the source root.
        real = f.resolve()
        if src.is_dir() and not str(real).startswith(str(src)):
            raise ValueError(f"symlink escapes upload root: {f}")
        rel = str(f.relative_to(src)) if src.is_dir() else f.name
        size = f.stat().st_size
        total += size
        count += 1
        session.add(
            UploadFile(
                upload_file_id=new_id("upload_file"),
                upload_id=upload.upload_id,
                original_name=f.name,
                safe_name=f.name,
                relative_path=rel,
                size_bytes=size,
            )
        )
    upload.total_bytes = total
    upload.file_count = count
    upload.completed_at = datetime.now(timezone.utc)
    session.add(upload)
    session.commit()
    session.refresh(upload)
    # Record the resolved source root so intake can find the files.
    return upload


def upload_source_dir(upload: Upload) -> Path:
    """Resolve the on-disk directory backing an upload (for inspection)."""
    if not upload.source_root:
        raise FileNotFoundError(f"upload {upload.upload_id} has no source_root")
    return Path(upload.source_root)

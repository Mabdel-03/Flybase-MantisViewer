#!/usr/bin/env python3
"""Create the DB schema and seed the dev user/project + example references.

Idempotent: safe to re-run. Run from the repo root:
    python scripts/seed_local_db.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for pkg in ["packages/flybase_shared", "apps/api"]:
    sys.path.insert(0, str(REPO / pkg))

from flybase_shared.configio import load_yaml_path  # noqa: E402
from flybase_api.config import load_settings  # noqa: E402
from flybase_api.db import get_engine, init_db  # noqa: E402
from flybase_api.models.db_models import Project, ReferenceGenome  # noqa: E402
from sqlmodel import Session, select  # noqa: E402


def _load_references() -> list[dict]:
    for name in ["references.yaml", "references.example.yaml"]:
        path = REPO / "configs" / name
        if path.exists():
            return load_yaml_path(path).get("references", [])
    return []


def main() -> int:
    settings = load_settings()
    init_db()
    now = datetime.now(timezone.utc)
    with Session(get_engine()) as session:
        if not session.get(Project, settings.dev_project_id):
            session.add(
                Project(
                    project_id=settings.dev_project_id,
                    name="Dev project",
                    owner_user_id=settings.dev_user_id,
                    visibility="private",
                    created_at=now,
                )
            )
            print(f"seeded project {settings.dev_project_id}")
        existing = {r.reference_id for r in session.exec(select(ReferenceGenome)).all()}
        for ref in _load_references():
            if ref["reference_id"] in existing:
                continue
            session.add(
                ReferenceGenome(
                    reference_id=ref["reference_id"],
                    display_name=ref.get("display_name", ref["reference_id"]),
                    organism=ref.get("organism", "unknown"),
                    build=ref.get("build", ""),
                    provider=ref.get("provider", "admin"),
                    path_on_hpc=ref.get("path_on_hpc"),
                    cellranger_compatible=bool(ref.get("cellranger_compatible", False)),
                    gene_id_namespace=ref.get("gene_id_namespace", "unknown"),
                    gene_symbol_column=ref.get("gene_symbol_column"),
                    alias_table_path=ref.get("alias_table_path"),
                    active=bool(ref.get("active", True)),
                    created_at=now,
                )
            )
            print(f"seeded reference {ref['reference_id']}")
        session.commit()
    print(f"DB ready at {settings.db_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

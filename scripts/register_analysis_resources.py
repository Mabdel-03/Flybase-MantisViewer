#!/usr/bin/env python3
"""Register checksum-verified, offline analysis resources as an administrator."""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml
from sqlmodel import Session, select

from flybase_api.db import get_engine, init_db
from flybase_api.models.db_models import AnalysisResource
from flybase_api.services.analysis_resource_service import create_resource


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("--project-id", default="admin")
    parser.add_argument(
        "--project-owned", action="store_true", help="Register for one project instead of globally"
    )
    args = parser.parse_args()
    document = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
    resources = document.get("resources", [])
    if not resources:
        raise SystemExit("configuration contains no resources")
    init_db()
    with Session(get_engine()) as session:
        for item in resources:
            existing = session.exec(
                select(AnalysisResource).where(
                    AnalysisResource.name == item["name"],
                    AnalysisResource.version == str(item["version"]),
                    AnalysisResource.project_id
                    == (args.project_id if args.project_owned else None),
                )
            ).first()
            if existing:
                print(
                    f"exists  {existing.analysis_resource_id}  {existing.name} {existing.version}"
                )
                continue
            row = create_resource(
                session,
                project_id=args.project_id,
                global_resource=not args.project_owned,
                name=item["name"],
                kind=item["kind"],
                organism=item["organism"],
                version=str(item["version"]),
                gene_id_namespace=item["gene_id_namespace"],
                local_path=item["local_path"],
                metadata=item.get("metadata", {}),
                expected_sha256=item.get("expected_sha256"),
            )
            print(f"created {row.analysis_resource_id}  {row.name} {row.version}  {row.sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

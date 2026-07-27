"""add analysis runs, metadata, resources, caches and artifact links

Revision ID: 8f3c2b57a912
Revises: 1d8fbfeb69ee
Create Date: 2026-07-20 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "8f3c2b57a912"
down_revision: str | None = "1d8fbfeb69ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.add_column(
            sa.Column(
                "analysis_profile",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )

    op.create_table(
        "metadata_attachments",
        sa.Column("metadata_attachment_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_by", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("display_name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("path", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("key_column", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("profile", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
    )
    op.create_index("ix_metadata_attachments_dataset_id", "metadata_attachments", ["dataset_id"])
    op.create_index("ix_metadata_attachments_project_id", "metadata_attachments", ["project_id"])

    op.create_table(
        "analysis_resources",
        sa.Column("analysis_resource_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("kind", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("organism", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("gene_id_namespace", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("version", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("path", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("sha256", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
    )
    op.create_index("ix_analysis_resources_project_id", "analysis_resources", ["project_id"])
    op.create_index("ix_analysis_resources_kind", "analysis_resources", ["kind"])
    op.create_index("ix_analysis_resources_organism", "analysis_resources", ["organism"])

    op.create_table(
        "analysis_runs",
        sa.Column("analysis_run_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("submitted_by", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("analysis_type", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("spec", sa.JSON(), nullable=True),
        sa.Column("current_stage", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("slurm_jobs", sa.JSON(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("result_summary", sa.JSON(), nullable=True),
        sa.Column("failure_summary", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
    )
    op.create_index("ix_analysis_runs_dataset_id", "analysis_runs", ["dataset_id"])
    op.create_index("ix_analysis_runs_project_id", "analysis_runs", ["project_id"])
    op.create_index("ix_analysis_runs_analysis_type", "analysis_runs", ["analysis_type"])
    op.create_index(
        "ix_analysis_runs_project_created", "analysis_runs", ["project_id", "created_at"]
    )

    op.create_table(
        "analysis_events",
        sa.Column("analysis_event_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("analysis_run_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("level", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("stage", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("message", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.analysis_run_id"]),
    )
    op.create_index("ix_analysis_events_analysis_run_id", "analysis_events", ["analysis_run_id"])
    op.create_index(
        "ix_analysis_events_run_ts", "analysis_events", ["analysis_run_id", "timestamp"]
    )

    op.create_table(
        "analysis_caches",
        sa.Column("analysis_cache_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("source_analysis_run_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("kind", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("cache_key", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("path", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
        sa.ForeignKeyConstraint(["source_analysis_run_id"], ["analysis_runs.analysis_run_id"]),
    )
    op.create_index("ix_analysis_caches_dataset_id", "analysis_caches", ["dataset_id"])
    op.create_index("ix_analysis_caches_project_id", "analysis_caches", ["project_id"])
    op.create_index(
        "ix_analysis_caches_source_analysis_run_id", "analysis_caches", ["source_analysis_run_id"]
    )
    op.create_index("ix_analysis_caches_kind", "analysis_caches", ["kind"])
    op.create_index(
        "ux_analysis_cache_key", "analysis_caches", ["project_id", "cache_key"], unique=True
    )

    with op.batch_alter_table("artifacts") as batch_op:
        batch_op.add_column(
            sa.Column("analysis_run_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_artifacts_analysis_run_id",
            "analysis_runs",
            ["analysis_run_id"],
            ["analysis_run_id"],
        )
        batch_op.create_index("ix_artifacts_analysis_run_id", ["analysis_run_id"])


def downgrade() -> None:
    with op.batch_alter_table("artifacts") as batch_op:
        batch_op.drop_index("ix_artifacts_analysis_run_id")
        batch_op.drop_constraint("fk_artifacts_analysis_run_id", type_="foreignkey")
        batch_op.drop_column("analysis_run_id")
    op.drop_index("ux_analysis_cache_key", table_name="analysis_caches")
    op.drop_table("analysis_caches")
    op.drop_table("analysis_events")
    op.drop_table("analysis_runs")
    op.drop_table("analysis_resources")
    op.drop_table("metadata_attachments")
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.drop_column("analysis_profile")

"""add modular processing plans, task runs, sweep candidates and decisions

Revision ID: c4b1e2f97d10
Revises: 8f3c2b57a912
Create Date: 2026-07-20 16:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "c4b1e2f97d10"
down_revision: str | None = "8f3c2b57a912"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("processing_plans") as batch:
        batch.add_column(sa.Column("experience_mode", sqlmodel.sql.sqltypes.AutoString(), nullable=False, server_default="automatic"))
        batch.add_column(sa.Column("catalog_version", sqlmodel.sql.sqltypes.AutoString(), nullable=False, server_default="processing_catalog_v1"))
        batch.add_column(sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("sections", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
        batch.add_column(sa.Column("compute_estimate", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        batch.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("finalized_at", sa.DateTime(), nullable=True))

    with op.batch_alter_table("processing_jobs") as batch:
        batch.add_column(sa.Column("current_section_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("awaiting_decision_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("result_dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("execution_backend", sqlmodel.sql.sqltypes.AutoString(), nullable=False, server_default="local"))

    op.create_table(
        "processing_sweep_candidates",
        sa.Column("processing_sweep_candidate_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("processing_job_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("section_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("score_breakdown", sa.JSON(), nullable=False),
        sa.Column("recommendation_reason", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("output_artifact_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.processing_job_id"]),
    )
    op.create_index("ix_processing_sweep_candidates_processing_job_id", "processing_sweep_candidates", ["processing_job_id"])
    op.create_index("ix_processing_sweep_candidates_section_id", "processing_sweep_candidates", ["section_id"])
    op.create_index("ix_processing_candidate_job_section", "processing_sweep_candidates", ["processing_job_id", "section_id"])

    op.create_table(
        "processing_task_runs",
        sa.Column("processing_task_run_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("processing_job_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("section_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("stage_name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("candidate_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("slurm_jobs", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("input_artifact_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("output_artifact_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("failure_summary", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.processing_job_id"]),
    )
    op.create_index("ix_processing_task_runs_processing_job_id", "processing_task_runs", ["processing_job_id"])
    op.create_index("ix_processing_task_runs_section_id", "processing_task_runs", ["section_id"])
    op.create_index("ix_processing_task_runs_candidate_id", "processing_task_runs", ["candidate_id"])
    op.create_index("ix_processing_task_job_section", "processing_task_runs", ["processing_job_id", "section_id"])

    op.create_table(
        "processing_decisions",
        sa.Column("processing_decision_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("processing_job_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("section_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("kind", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("prompt", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("recommended_option_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("recommendation", sa.JSON(), nullable=False),
        sa.Column("selected_option_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("selection_source", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.processing_job_id"]),
    )
    op.create_index("ix_processing_decisions_processing_job_id", "processing_decisions", ["processing_job_id"])
    op.create_index("ix_processing_decisions_section_id", "processing_decisions", ["section_id"])
    op.create_index("ix_processing_decision_job_status", "processing_decisions", ["processing_job_id", "status"])

    with op.batch_alter_table("artifacts") as batch:
        batch.add_column(sa.Column("processing_task_run_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("processing_sweep_candidate_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("section_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("mime_type", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
        batch.add_column(sa.Column("metadata", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        batch.add_column(sa.Column("retention_class", sqlmodel.sql.sqltypes.AutoString(), nullable=False, server_default="diagnostic"))
        batch.create_index("ix_artifacts_processing_task_run_id", ["processing_task_run_id"])
        batch.create_index("ix_artifacts_processing_sweep_candidate_id", ["processing_sweep_candidate_id"])
        batch.create_index("ix_artifacts_section_id", ["section_id"])


def downgrade() -> None:
    with op.batch_alter_table("artifacts") as batch:
        batch.drop_index("ix_artifacts_section_id")
        batch.drop_index("ix_artifacts_processing_sweep_candidate_id")
        batch.drop_index("ix_artifacts_processing_task_run_id")
        for name in ["retention_class", "metadata", "mime_type", "section_id", "processing_sweep_candidate_id", "processing_task_run_id"]:
            batch.drop_column(name)
    op.drop_table("processing_decisions")
    op.drop_table("processing_task_runs")
    op.drop_table("processing_sweep_candidates")
    with op.batch_alter_table("processing_jobs") as batch:
        for name in ["execution_backend", "result_dataset_id", "awaiting_decision_id", "current_section_id"]:
            batch.drop_column(name)
    with op.batch_alter_table("processing_plans") as batch:
        for name in ["finalized_at", "updated_at", "compute_estimate", "sections", "revision", "catalog_version", "experience_mode"]:
            batch.drop_column(name)

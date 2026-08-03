"""add scientific sessions and findings for co-scientist memory"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "a1c2e3f4g5h6"
down_revision: str | None = "b7a3d1e24f80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "scientific_sessions",
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("user_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
    )
    op.create_index("ix_scientific_sessions_dataset_id", "scientific_sessions", ["dataset_id"])
    op.create_index("ix_scientific_sessions_project_id", "scientific_sessions", ["project_id"])
    op.create_index("ix_scientific_sessions_user_id", "scientific_sessions", ["user_id"])
    op.create_index("ix_sci_session_ds_user", "scientific_sessions", ["dataset_id", "user_id"])

    op.create_table(
        "findings",
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("scientific_session_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("source_analysis_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("category", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("entity", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("direction", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
        sa.ForeignKeyConstraint(["scientific_session_id"], ["scientific_sessions.id"]),
        sa.ForeignKeyConstraint(["source_analysis_id"], ["analysis_runs.analysis_run_id"]),
    )
    op.create_index("ix_findings_dataset_id", "findings", ["dataset_id"])
    op.create_index("ix_findings_project_id", "findings", ["project_id"])
    op.create_index("ix_findings_scientific_session_id", "findings", ["scientific_session_id"])
    op.create_index("ix_findings_source_analysis_id", "findings", ["source_analysis_id"])
    op.create_index("ix_findings_category", "findings", ["category"])
    op.create_index("ix_findings_ds_category", "findings", ["dataset_id", "category"])


def downgrade() -> None:
    op.drop_index("ix_findings_ds_category", table_name="findings")
    op.drop_index("ix_findings_category", table_name="findings")
    op.drop_index("ix_findings_source_analysis_id", table_name="findings")
    op.drop_index("ix_findings_scientific_session_id", table_name="findings")
    op.drop_index("ix_findings_project_id", table_name="findings")
    op.drop_index("ix_findings_dataset_id", table_name="findings")
    op.drop_table("findings")
    op.drop_index("ix_sci_session_ds_user", table_name="scientific_sessions")
    op.drop_index("ix_scientific_sessions_user_id", table_name="scientific_sessions")
    op.drop_index("ix_scientific_sessions_project_id", table_name="scientific_sessions")
    op.drop_index("ix_scientific_sessions_dataset_id", table_name="scientific_sessions")
    op.drop_table("scientific_sessions")

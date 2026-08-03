"""add evidence edges for scientific graph (Phase 2)"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "b2c3d4e5f6g7"
down_revision: str | None = "a1c2e3f4g5h6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "evidence_edges",
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("source_type", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("source_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("relationship", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("target_type", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("target_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
    )
    op.create_index("ix_evidence_edges_dataset_id", "evidence_edges", ["dataset_id"])
    op.create_index("ix_evidence_edges_project_id", "evidence_edges", ["project_id"])
    op.create_index("ix_evidence_edges_src", "evidence_edges", ["source_type", "source_id"])


def downgrade() -> None:
    op.drop_index("ix_evidence_edges_src", table_name="evidence_edges")
    op.drop_index("ix_evidence_edges_project_id", table_name="evidence_edges")
    op.drop_index("ix_evidence_edges_dataset_id", table_name="evidence_edges")
    op.drop_table("evidence_edges")

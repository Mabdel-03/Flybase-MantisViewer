"""add reusable gene bags for the co-scientist and viewer"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "b7a3d1e24f80"
down_revision: str | None = "c4b1e2f97d10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gene_bags",
        sa.Column("gene_bag_id", sqlmodel.sql.sqltypes.AutoString(), primary_key=True),
        sa.Column("project_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("dataset_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("description", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("genes", sa.JSON(), nullable=True),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_by", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"]),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.dataset_id"]),
    )
    op.create_index("ix_gene_bags_project_id", "gene_bags", ["project_id"])
    op.create_index("ix_gene_bags_dataset_id", "gene_bags", ["dataset_id"])


def downgrade() -> None:
    op.drop_index("ix_gene_bags_dataset_id", table_name="gene_bags")
    op.drop_index("ix_gene_bags_project_id", table_name="gene_bags")
    op.drop_table("gene_bags")

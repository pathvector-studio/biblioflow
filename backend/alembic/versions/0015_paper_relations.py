"""paper_relations (manual "related" links between papers)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paper_relations",
        sa.Column(
            "paper_a_id", pg.UUID(as_uuid=True), sa.ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "paper_b_id", pg.UUID(as_uuid=True), sa.ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("created_by", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("paper_a_id < paper_b_id", name="ordered"),
    )
    op.create_index("ix_paper_relations_paper_b_id", "paper_relations", ["paper_b_id"])


def downgrade() -> None:
    op.drop_index("ix_paper_relations_paper_b_id", table_name="paper_relations")
    op.drop_table("paper_relations")

"""paper_citations (extracted citation edges from References/Bibliography)

Revision ID: 0017
Revises: 0016
Create Date: 2027-01-02
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paper_citations",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "workspace_id", pg.UUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "source_paper_id", pg.UUID(as_uuid=True), sa.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "target_paper_id", pg.UUID(as_uuid=True), sa.ForeignKey("papers.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("target_doi", sa.String(255), nullable=True),
        sa.Column("target_arxiv_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_paper_citations_workspace_id", "paper_citations", ["workspace_id"])
    op.create_index("ix_paper_citations_source_paper_id", "paper_citations", ["source_paper_id"])
    op.create_index("ix_paper_citations_target_paper_id", "paper_citations", ["target_paper_id"])


def downgrade() -> None:
    op.drop_index("ix_paper_citations_target_paper_id", table_name="paper_citations")
    op.drop_index("ix_paper_citations_source_paper_id", table_name="paper_citations")
    op.drop_index("ix_paper_citations_workspace_id", table_name="paper_citations")
    op.drop_table("paper_citations")

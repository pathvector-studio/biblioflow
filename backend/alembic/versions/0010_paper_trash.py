"""papers.deleted_at / deleted_by (trash and restore)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("papers", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "papers",
        sa.Column(
            "deleted_by",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_papers_deleted_by_users"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_papers_workspace_deleted_at",
        "papers",
        ["workspace_id", "deleted_at"],
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )


def downgrade() -> None:
    # Trashed papers would reappear in every list after a downgrade: drop them for good first.
    op.execute("DELETE FROM papers WHERE deleted_at IS NOT NULL")
    op.drop_index("ix_papers_workspace_deleted_at", table_name="papers")
    op.drop_constraint("fk_papers_deleted_by_users", "papers", type_="foreignkey")
    op.drop_column("papers", "deleted_by")
    op.drop_column("papers", "deleted_at")

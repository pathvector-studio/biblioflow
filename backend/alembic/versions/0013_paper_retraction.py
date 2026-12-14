"""papers.retraction_* columns (retraction warning)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("papers", sa.Column("retraction_status", sa.String(32), nullable=True))
    op.add_column("papers", sa.Column("retraction_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("papers", sa.Column("retraction_info", pg.JSONB(), nullable=True))
    op.add_column("papers", sa.Column("retraction_dismissed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("papers", "retraction_dismissed_at")
    op.drop_column("papers", "retraction_info")
    op.drop_column("papers", "retraction_checked_at")
    op.drop_column("papers", "retraction_status")

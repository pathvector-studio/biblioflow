"""add underline value to annotation_kind enum

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-14
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE annotation_kind ADD VALUE IF NOT EXISTS 'underline'")


def downgrade() -> None:
    op.execute("UPDATE annotations SET kind = 'highlight' WHERE kind = 'underline'")
    op.execute("CREATE TYPE annotation_kind_old AS ENUM ('highlight', 'area', 'note')")
    op.execute(
        "ALTER TABLE annotations ALTER COLUMN kind TYPE annotation_kind_old USING kind::text::annotation_kind_old"
    )
    op.execute("DROP TYPE annotation_kind")
    op.execute("ALTER TYPE annotation_kind_old RENAME TO annotation_kind")

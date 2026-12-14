"""books: identifier_type 'isbn', papers.item_type, papers.publisher

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD VALUE may run inside the migration's transaction (PostgreSQL 12+); the value is not used before commit.
    op.execute("ALTER TYPE identifier_type ADD VALUE IF NOT EXISTS 'isbn'")
    pg.ENUM("paper", "book", "chapter", "phdthesis", "mastersthesis", name="item_type").create(
        op.get_bind(), checkfirst=True
    )
    op.add_column(
        "papers",
        sa.Column(
            "item_type",
            pg.ENUM("paper", "book", "chapter", "phdthesis", "mastersthesis", name="item_type", create_type=False),
            nullable=False,
            server_default=sa.text("'paper'"),
        ),
    )
    # Backfill chapter/thesis rows created before 0014 (when item_type was inferred only from BibTeX).
    op.execute(
        """
        UPDATE papers
        SET item_type = CASE
          WHEN bibtex ~* '(^|\\n)[ \\t]*@(incollection|inbook)[ \\t\\r\\n]*[{(]' THEN 'chapter'::item_type
          WHEN bibtex ~* '(^|\\n)[ \\t]*@mastersthesis[ \\t\\r\\n]*[{(]' THEN 'mastersthesis'::item_type
          WHEN bibtex ~* '(^|\\n)[ \\t]*@phdthesis[ \\t\\r\\n]*[{(]' THEN 'phdthesis'::item_type
          ELSE 'paper'::item_type
        END
        WHERE bibtex IS NOT NULL
        """
    )
    op.add_column("papers", sa.Column("publisher", sa.Text(), nullable=True))


def downgrade() -> None:
    # Books cannot be represented before 0014: drop them (annotations, links and chunks go via ON DELETE CASCADE).
    # Guarded with IF EXISTS so a re-run (or a test database stamped by another branch's 0014) still downgrades.
    op.execute("DELETE FROM papers WHERE identifier_type::text = 'isbn'")
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM information_schema.columns
                     WHERE table_name = 'papers' AND column_name = 'item_type') THEN
            DELETE FROM papers WHERE item_type::text = 'book';
          END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE papers DROP COLUMN IF EXISTS publisher")
    op.execute("ALTER TABLE papers DROP COLUMN IF EXISTS item_type")
    op.execute("DROP TYPE IF EXISTS item_type")
    # PostgreSQL cannot drop an enum value: rebuild identifier_type without 'isbn'.
    op.execute("ALTER TYPE identifier_type RENAME TO identifier_type_old")
    op.execute("CREATE TYPE identifier_type AS ENUM ('arxiv', 'doi', 'internal')")
    op.execute(
        "ALTER TABLE papers ALTER COLUMN identifier_type TYPE identifier_type "
        "USING identifier_type::text::identifier_type"
    )
    op.execute("DROP TYPE identifier_type_old")

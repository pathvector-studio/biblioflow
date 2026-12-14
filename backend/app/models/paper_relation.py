import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin


class PaperRelation(CreatedAtMixin, Base):
    """An undirected "related" link between two papers of the same workspace (one row per pair, a < b)."""

    __tablename__ = "paper_relations"
    __table_args__ = (
        CheckConstraint("paper_a_id < paper_b_id", name="ordered"),
        Index("ix_paper_relations_paper_b_id", "paper_b_id"),
    )

    paper_a_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    paper_b_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

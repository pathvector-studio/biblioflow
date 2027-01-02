import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPKMixin


class PaperCitation(UUIDPKMixin, CreatedAtMixin, Base):
    """A directed citation edge extracted from a paper's References/Bibliography section."""

    __tablename__ = "paper_citations"
    __table_args__ = (
        Index("ix_paper_citations_workspace_id", "workspace_id"),
        Index("ix_paper_citations_source_paper_id", "source_paper_id"),
        Index("ix_paper_citations_target_paper_id", "target_paper_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    source_paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
    )
    target_paper_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("papers.id", ondelete="SET NULL"), nullable=True
    )
    target_doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

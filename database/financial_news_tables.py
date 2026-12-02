"""SQLAlchemy tables for curated financial news sources, briefs, and dismissals."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class NewsSourceTable(Base):
    """Curated official and creator RSS/Atom feed sources."""

    __tablename__ = "news_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    feed_url: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utc_now_naive)


class FinancialBriefTable(Base):
    """Persisted financial news briefs with official and creator attribution."""

    __tablename__ = "financial_briefs"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="general")
    headline: Mapped[str] = mapped_column(String(200), nullable=False)
    impact_line: Mapped[str] = mapped_column(String(280), nullable=False)
    official_source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    official_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    creator_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    creator_video_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    creator_video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utc_now_naive)

    __table_args__ = (
        Index("idx_financial_briefs_expires_at", "expires_at"),
        Index("idx_financial_briefs_category", "category"),
        Index("idx_financial_briefs_published_at", "published_at"),
    )


class FamilyBriefDismissalTable(Base):
    """Tracks which financial briefs a family has dismissed from their banner."""

    __tablename__ = "family_brief_dismissals"

    id: Mapped[int] = mapped_column(primary_key=True)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="CASCADE"), nullable=False
    )
    brief_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("financial_briefs.id", ondelete="CASCADE"), nullable=False
    )
    dismissed_at: Mapped[datetime] = mapped_column(DateTime, default=_utc_now_naive)

    __table_args__ = (
        UniqueConstraint("familia_id", "brief_id", name="uq_family_brief_dismissal"),
        Index("idx_family_brief_dismissals_familia", "familia_id"),
    )

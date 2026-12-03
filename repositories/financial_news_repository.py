"""Repository for curated financial news sources, briefs, and dismissals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from result import Err, Ok, Result
from sqlalchemy import case, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database.financial_news_tables import (
    FamilyBriefDismissalTable,
    FinancialBriefTable,
    NewsSourceTable,
)
from models.errors import DatabaseError
from models.financial_news_model import (
    FinancialBrief,
    FinancialNewsCategory,
    NewsSource,
    NewsSourceType,
    normalize_utc_naive,
)


class FinancialNewsRepository:
    """Data-access layer for financial news curation and per-family dismissals."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _source_to_domain(row: NewsSourceTable) -> NewsSource:
        return NewsSource(
            id=row.id,
            name=row.name,
            source_type=NewsSourceType(row.source_type),
            feed_url=row.feed_url,
            active=row.active,
        )

    @staticmethod
    def _brief_to_domain(row: FinancialBriefTable) -> FinancialBrief:
        return FinancialBrief(
            id=row.id,
            external_id=row.external_id,
            category=FinancialNewsCategory(row.category),
            headline=row.headline,
            impact_line=row.impact_line,
            official_source_name=row.official_source_name,
            official_url=row.official_url,
            creator_name=row.creator_name,
            creator_video_title=row.creator_video_title,
            creator_video_url=row.creator_video_url,
            published_at=row.published_at,
            expires_at=row.expires_at,
        )

    def count_sources(self) -> Result[int, DatabaseError]:
        """Return total count of configured sources (active and inactive)."""
        try:
            count = self.session.query(NewsSourceTable).count()
            return Ok(count)
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error counting news sources: {exc}"))

    def list_active_sources(self) -> Result[list[NewsSource], DatabaseError]:
        """Return all active configured news/creator sources."""
        try:
            rows = (
                self.session.query(NewsSourceTable)
                .filter(NewsSourceTable.active.is_(True))
                .order_by(NewsSourceTable.id.asc())
                .all()
            )
            return Ok([self._source_to_domain(row) for row in rows])
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error listing active news sources: {exc}"))

    def upsert_source(self, source: NewsSource) -> Result[NewsSource, DatabaseError]:
        """Insert or update a curated news source deduplicated by feed_url."""
        try:
            existing = (
                self.session.query(NewsSourceTable)
                .filter(NewsSourceTable.feed_url == source.feed_url)
                .first()
            )
            if existing is not None:
                existing.name = source.name
                existing.source_type = source.source_type.value
                existing.active = source.active
                self.session.flush()
                return Ok(self._source_to_domain(existing))

            row = NewsSourceTable(
                name=source.name,
                source_type=source.source_type.value,
                feed_url=source.feed_url,
                active=source.active,
            )
            self.session.add(row)
            self.session.flush()
            return Ok(self._source_to_domain(row))
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error upserting news source: {exc}"))

    def upsert_brief(
        self, brief: FinancialBrief
    ) -> Result[tuple[FinancialBrief, bool], DatabaseError]:
        """Insert or update a financial brief keyed by external_id."""
        try:
            existing = (
                self.session.query(FinancialBriefTable)
                .filter(FinancialBriefTable.external_id == brief.external_id)
                .first()
            )
            if existing is not None:
                existing.category = brief.category.value
                existing.headline = brief.headline
                existing.impact_line = brief.impact_line
                existing.official_source_name = brief.official_source_name
                existing.official_url = brief.official_url
                if brief.creator_video_url is not None:
                    existing.creator_name = brief.creator_name
                    existing.creator_video_title = brief.creator_video_title
                    existing.creator_video_url = brief.creator_video_url
                existing.published_at = brief.published_at
                existing.expires_at = brief.expires_at
                self.session.flush()
                return Ok((self._brief_to_domain(existing), False))

            row = FinancialBriefTable(
                external_id=brief.external_id,
                category=brief.category.value,
                headline=brief.headline,
                impact_line=brief.impact_line,
                official_source_name=brief.official_source_name,
                official_url=brief.official_url,
                creator_name=brief.creator_name,
                creator_video_title=brief.creator_video_title,
                creator_video_url=brief.creator_video_url,
                published_at=brief.published_at,
                expires_at=brief.expires_at,
            )
            self.session.add(row)
            self.session.flush()
            return Ok((self._brief_to_domain(row), True))
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error upserting financial brief: {exc}"))

    def attach_creator_analysis(
        self,
        brief_id: int,
        creator_name: str,
        video_title: str,
        video_url: str,
    ) -> Result[FinancialBrief, DatabaseError]:
        """Attach a creator video analysis link to an existing official brief."""
        try:
            row = (
                self.session.query(FinancialBriefTable)
                .filter(FinancialBriefTable.id == brief_id)
                .first()
            )
            if row is None:
                return Err(DatabaseError(f"Financial brief {brief_id} not found."))

            row.creator_name = creator_name
            row.creator_video_title = video_title
            row.creator_video_url = video_url
            self.session.flush()
            return Ok(self._brief_to_domain(row))
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error attaching creator analysis: {exc}"))

    def find_linkable_official_brief(
        self,
        category: FinancialNewsCategory,
        published_at: datetime,
        window_days: int = 7,
        now: datetime | None = None,
        creator_video_url: str | None = None,
    ) -> Result[FinancialBrief | None, DatabaseError]:
        """Find the newest unexpired official brief in the same category and window."""
        try:
            ref_published = normalize_utc_naive(published_at)
            ref_now = (
                normalize_utc_naive(now)
                if now is not None
                else datetime.now(UTC).replace(tzinfo=None)
            )
            window_start = ref_published - timedelta(days=window_days)
            window_end = ref_published + timedelta(days=window_days)

            link_condition = (
                or_(
                    FinancialBriefTable.creator_video_url.is_(None),
                    FinancialBriefTable.creator_video_url == creator_video_url,
                )
                if creator_video_url
                else FinancialBriefTable.creator_video_url.is_(None)
            )
            already_linked_priority = case(
                (FinancialBriefTable.creator_video_url == creator_video_url, 1),
                else_=0,
            )

            row = (
                self.session.query(FinancialBriefTable)
                .filter(
                    FinancialBriefTable.category == category.value,
                    FinancialBriefTable.official_url.isnot(None),
                    link_condition,
                    FinancialBriefTable.expires_at > ref_now,
                    FinancialBriefTable.published_at >= window_start,
                    FinancialBriefTable.published_at <= window_end,
                )
                .order_by(
                    already_linked_priority.desc(),
                    FinancialBriefTable.published_at.desc(),
                    FinancialBriefTable.id.desc(),
                )
                .first()
            )
            return Ok(self._brief_to_domain(row) if row is not None else None)
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error finding linkable official brief: {exc}"))

    def list_active_briefs(
        self,
        familia_id: int,
        now: datetime | None = None,
        limit: int = 5,
        category: FinancialNewsCategory | None = None,
    ) -> Result[list[FinancialBrief], DatabaseError]:
        """List unexpired briefs for a family, excluding dismissed ones."""
        if limit <= 0:
            return Ok([])
        try:
            ref_now = (
                normalize_utc_naive(now)
                if now is not None
                else datetime.now(UTC).replace(tzinfo=None)
            )
            dismissed_ids = select(FamilyBriefDismissalTable.brief_id).where(
                FamilyBriefDismissalTable.familia_id == familia_id
            )
            official_priority = case(
                (FinancialBriefTable.official_url.isnot(None), 1),
                else_=0,
            )
            query = self.session.query(FinancialBriefTable).filter(
                FinancialBriefTable.expires_at > ref_now,
                ~FinancialBriefTable.id.in_(dismissed_ids),
            )
            if category is not None:
                query = query.filter(FinancialBriefTable.category == category.value)
            rows = (
                query.order_by(
                    official_priority.desc(),
                    FinancialBriefTable.published_at.desc(),
                    FinancialBriefTable.id.desc(),
                )
                .limit(limit)
                .all()
            )
            return Ok([self._brief_to_domain(row) for row in rows])
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error listing active financial briefs: {exc}"))

    def dismiss_brief(
        self, familia_id: int, brief_id: int
    ) -> Result[None, DatabaseError]:
        """Record a family dismissal idempotently."""
        try:
            existing = (
                self.session.query(FamilyBriefDismissalTable)
                .filter(
                    FamilyBriefDismissalTable.familia_id == familia_id,
                    FamilyBriefDismissalTable.brief_id == brief_id,
                )
                .first()
            )
            if existing is not None:
                return Ok(None)

            row = FamilyBriefDismissalTable(
                familia_id=familia_id,
                brief_id=brief_id,
            )
            self.session.add(row)
            self.session.flush()
            return Ok(None)
        except SQLAlchemyError as exc:
            return Err(DatabaseError(f"Error dismissing financial brief: {exc}"))

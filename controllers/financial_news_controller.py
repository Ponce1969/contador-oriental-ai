"""Controller for serving and dismissing curated Uruguayan financial news."""

from __future__ import annotations

import logging

from core.sqlalchemy_session import get_db_session
from models.financial_news_model import FinancialBrief, FinancialNewsCategory
from repositories.financial_news_repository import FinancialNewsRepository
from services.domain.financial_news_service import FinancialNewsService

logger = logging.getLogger(__name__)


class FinancialNewsController:
    """Defensive UI controller for financial news briefs and family dismissals."""

    def get_active_briefs(
        self,
        familia_id: int,
        limit: int = 3,
        category: FinancialNewsCategory | None = None,
    ) -> list[FinancialBrief]:
        """Return up to `limit` active non-dismissed briefs for the dashboard."""
        try:
            with get_db_session() as session:
                repo = FinancialNewsRepository(session)
                service = FinancialNewsService(repository=repo, providers={})
                res = service.get_active_briefs(
                    familia_id=familia_id,
                    limit=limit,
                    category=category,
                )
                if res.is_err():
                    logger.warning(
                        "[FINANCIAL_NEWS] Error loading briefs: %s",
                        res.unwrap_err().message,
                    )
                    return []
                return res.unwrap()
        except Exception as exc:
            logger.warning("[FINANCIAL_NEWS] Unexpected error loading briefs: %s", exc)
            return []

    def get_all_active_briefs(
        self,
        familia_id: int,
        limit: int = 12,
        category: FinancialNewsCategory | None = None,
    ) -> list[FinancialBrief]:
        """Return a bounded list of active briefs, optionally filtered by category."""
        return self.get_active_briefs(
            familia_id=familia_id,
            limit=limit,
            category=category,
        )

    def dismiss_brief(self, familia_id: int, brief_id: int) -> bool:
        """Persist a family dismissal for a brief, returning True on success."""
        try:
            with get_db_session() as session:
                repo = FinancialNewsRepository(session)
                service = FinancialNewsService(repository=repo, providers={})
                res = service.dismiss_brief(familia_id=familia_id, brief_id=brief_id)
                if res.is_err():
                    logger.warning(
                        "[FINANCIAL_NEWS] Error dismissing brief %s: %s",
                        brief_id,
                        res.unwrap_err().message,
                    )
                    return False
                session.commit()
                return True
        except Exception as exc:
            logger.warning(
                "[FINANCIAL_NEWS] Unexpected error dismissing brief %s: %s",
                brief_id,
                exc,
            )
            return False

"""Background scheduler for periodic financial news feed ingestion."""

from __future__ import annotations

import asyncio
import logging

from core.sqlalchemy_session import get_db_session
from models.financial_news_model import NewsSourceType
from repositories.financial_news_repository import FinancialNewsRepository
from services.domain.financial_news_service import FinancialNewsService
from services.infrastructure.rss_news_providers import (
    OfficialRssProvider,
    YouTubeRssProvider,
)
from services.interfaces.news_source_provider import NewsSourceProvider

logger = logging.getLogger(__name__)

_UPDATE_INTERVAL = 6 * 60 * 60


async def update_financial_news() -> None:
    """Sync active official and creator feeds into PostgreSQL without blocking UI."""
    try:
        providers: dict[NewsSourceType, NewsSourceProvider] = {
            NewsSourceType.OFFICIAL: OfficialRssProvider(),
            NewsSourceType.CREATOR: YouTubeRssProvider(),
        }
        with get_db_session() as session:
            repo = FinancialNewsRepository(session)
            service = FinancialNewsService(repository=repo, providers=providers)
            seed_res = service.ensure_default_sources()
            if seed_res.is_err():
                logger.warning(
                    "[FINANCIAL_NEWS] Error seeding default sources: %s",
                    seed_res.unwrap_err().message,
                )
            result = await service.sync_all_sources()
            if result.is_err():
                logger.warning(
                    "[FINANCIAL_NEWS] Sync error: %s",
                    result.unwrap_err().message,
                )
                return

            session.commit()
            summary = result.unwrap()
            logger.info(
                "[FINANCIAL_NEWS] Sync complete: processed=%s failed=%s "
                "created=%s updated=%s linked=%s skipped=%s",
                summary.sources_processed,
                summary.sources_failed,
                summary.briefs_created,
                summary.briefs_updated,
                summary.briefs_linked,
                summary.items_skipped,
            )
    except Exception as exc:
        logger.error("[FINANCIAL_NEWS] Unexpected scheduler error: %s", exc)


async def financial_news_scheduler() -> None:
    """Background task: runs on startup and repeats every 6 hours."""
    await update_financial_news()

    while True:
        await asyncio.sleep(_UPDATE_INTERVAL)
        await update_financial_news()

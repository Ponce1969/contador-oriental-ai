"""Port protocol for external financial news and creator feed providers."""

from __future__ import annotations

from typing import Protocol

from result import Result

from models.errors import AppError
from models.financial_news_model import NewsSource, RawNewsItem


class NewsSourceProvider(Protocol):
    """Port interface for fetching normalized items from a news or creator feed."""

    async def fetch_items(
        self,
        source: NewsSource,
        limit: int = 10,
    ) -> Result[list[RawNewsItem], AppError]:
        """Fetch and normalize up to `limit` items from the given source."""
        ...

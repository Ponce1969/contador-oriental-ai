"""Domain service for categorizing, linking, and serving Uruguayan financial briefs."""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta

from result import Err, Ok, Result

from models.errors import AppError
from models.financial_news_model import (
    FinancialBrief,
    FinancialNewsCategory,
    IngestionSummary,
    NewsSource,
    NewsSourceType,
    RawNewsItem,
    normalize_utc_naive,
)
from repositories.financial_news_repository import FinancialNewsRepository
from services.interfaces.news_source_provider import NewsSourceProvider

logger = logging.getLogger(__name__)

_CATEGORY_KEYWORDS: tuple[tuple[FinancialNewsCategory, tuple[str, ...]], ...] = (
    (
        FinancialNewsCategory.PATENTE,
        ("sucive", "patente", "rodados", "vehiculo", "empadronamiento", "aforo"),
    ),
    (
        FinancialNewsCategory.IMPUESTOS,
        (
            "dgi",
            "irpf",
            "iass",
            "iva",
            "bps",
            "fonasa",
            "monotributo",
            "impuesto",
            "tributo",
            "declaracion jurada",
        ),
    ),
    (
        FinancialNewsCategory.DOLAR,
        (
            "bcu",
            "dolar",
            "cotizacion",
            "tipo de cambio",
            "peso uruguayo",
            "unidad indexada",
            "brou",
            "usd",
            "inflacion",
            "ipc",
            "real brasileno",
            "real brasileiro",
        ),
    ),
    (
        FinancialNewsCategory.TARIFAS,
        ("ute", "ose", "antel", "ancap", "tarifa", "combustible", "nafta", "gasoil"),
    ),
    (
        FinancialNewsCategory.SALARIOS,
        (
            "aguinaldo",
            "salario",
            "sueldo",
            "consejo de salarios",
            "laudo",
            "vacacional",
            "jubilacion",
            "previsional",
            "afap",
            "pension",
        ),
    ),
    (
        FinancialNewsCategory.AHORRO,
        (
            "ahorro",
            "plazo fijo",
            "letras de regulacion",
            "lrm",
            "inversion",
            "fondo",
            "invertir",
            "inversor",
            "bono",
            "cedear",
        ),
    ),
)

_CEREMONIAL_OFFICIAL_KEYWORDS: tuple[str, ...] = (
    "aniversario",
    "conferencia anual",
    "palabras del ministro",
    "acto protocolar",
    "saludo institucional",
)

DEFAULT_CURATED_NEWS_SOURCES: tuple[NewsSource, ...] = (
    NewsSource(
        name="MEF Uruguay",
        source_type=NewsSourceType.OFFICIAL,
        feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UCu6vr8WRDa_4vxKeZZS7sxg",
    ),
    NewsSource(
        name="Neurona News",
        source_type=NewsSourceType.CREATOR,
        feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UCE6qFi3uDmbxTJqQutMdfLw",
    ),
    NewsSource(
        name="Gastón Pérez - Finanzas Personales",
        source_type=NewsSourceType.CREATOR,
        feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC7e0Vos7HfCaq257UBc6f6g",
    ),
)

_GENERAL_FINANCE_KEYWORDS: tuple[str, ...] = (
    "finanzas",
    "presupuesto",
    "inflacion",
    "economia",
    "uruguay",
    "credito",
    "tarjeta",
    "cuotas",
    "banco",
    "brou",
    "ipc",
    "gasto",
)

_DEFAULT_IMPACT_LINES: dict[FinancialNewsCategory, str] = {
    FinancialNewsCategory.PATENTE: (
        "Revisá el impacto en tu presupuesto vehicular y vencimientos de SUCIVE."
    ),
    FinancialNewsCategory.IMPUESTOS: (
        "Verificá si este cambio tributario afecta tus liquidaciones o deducciones."
    ),
    FinancialNewsCategory.DOLAR: (
        "Tené en cuenta la variación cambiaria para tus gastos y metas en dólares."
    ),
    FinancialNewsCategory.TARIFAS: (
        "Actualizá tu estimación mensual de servicios básicos y transporte."
    ),
    FinancialNewsCategory.SALARIOS: (
        "Controlá cómo impacta en tus ingresos nominales, aguinaldo o aportes."
    ),
    FinancialNewsCategory.AHORRO: (
        "Evaluá el rendimiento frente a la inflación y tus metas de ahorro."
    ),
    FinancialNewsCategory.GENERAL: (
        "Consultá la fuente oficial o el análisis recomendado para más contexto."
    ),
}


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_folded = "".join(
        ch for ch in decomposed if not unicodedata.combining(ch)
    ).lower()
    return re.sub(r"\s+", " ", ascii_folded).strip()


def _contains_keyword(normalized_text: str, keyword: str) -> bool:
    if " " in keyword:
        return keyword in normalized_text
    return re.search(rf"\b{re.escape(keyword)}\b", normalized_text) is not None


def categorize_news_item(title: str, summary: str = "") -> FinancialNewsCategory:
    """Classify a news or creator item into a Uruguayan personal finance category."""
    combined = _normalize_text(f"{title} {summary}")
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(_contains_keyword(combined, kw) for kw in keywords):
            return category
    return FinancialNewsCategory.GENERAL


def is_relevant_financial_item(
    title: str,
    summary: str,
    source_type: NewsSourceType,
) -> bool:
    """Filter feeds so ceremonial or off-topic items stay out of the banner."""
    category = categorize_news_item(title, summary)
    combined = _normalize_text(f"{title} {summary}")
    if source_type == NewsSourceType.OFFICIAL:
        if category == FinancialNewsCategory.GENERAL and any(
            _contains_keyword(combined, kw) for kw in _CEREMONIAL_OFFICIAL_KEYWORDS
        ):
            return False
        return True
    if category != FinancialNewsCategory.GENERAL:
        return True
    return any(_contains_keyword(combined, kw) for kw in _GENERAL_FINANCE_KEYWORDS)


def build_impact_line(item: RawNewsItem, category: FinancialNewsCategory) -> str:
    """Build a concise one-line neutral Spanish summary for the dashboard banner."""
    summary = item.summary.strip()
    if len(summary) >= 24:
        if len(summary) <= 200:
            return summary
        return f"{summary[:197].rstrip(' ,;:-')}..."
    return _DEFAULT_IMPACT_LINES[category]


class FinancialNewsService:
    """Orchestrates feed ingestion, official-creator linking, and active queries."""

    def __init__(
        self,
        repository: FinancialNewsRepository,
        providers: dict[NewsSourceType, NewsSourceProvider],
        ttl_days: int = 14,
        link_window_days: int = 7,
    ) -> None:
        self._repository = repository
        self._providers = providers
        self._ttl_days = ttl_days
        self._link_window_days = link_window_days

    def ensure_default_sources(self) -> Result[int, AppError]:
        """Seed curated default sources when the news_sources table is empty."""
        count_res = self._repository.count_sources()
        if count_res.is_err():
            return Err(count_res.unwrap_err())
        if count_res.unwrap() > 0:
            return Ok(0)

        seeded = 0
        for source in DEFAULT_CURATED_NEWS_SOURCES:
            upsert_res = self._repository.upsert_source(source)
            if upsert_res.is_err():
                return Err(upsert_res.unwrap_err())
            seeded += 1
        return Ok(seeded)

    async def sync_all_sources(
        self,
        now: datetime | None = None,
        per_source_limit: int = 10,
    ) -> Result[IngestionSummary, AppError]:
        """Fetch active sources, classify items, link matching analyses, and persist."""
        sources_result = self._repository.list_active_sources()
        if sources_result.is_err():
            return Err(sources_result.unwrap_err())

        ref_now = (
            normalize_utc_naive(now)
            if now is not None
            else datetime.now(UTC).replace(tzinfo=None)
        )
        sources_processed = 0
        sources_failed = 0
        briefs_created = 0
        briefs_updated = 0
        briefs_linked = 0
        items_skipped = 0

        for source in sources_result.unwrap():
            provider = self._providers.get(source.source_type)
            if provider is None:
                logger.warning(
                    "No provider configured for source type %s (%s)",
                    source.source_type.value,
                    source.name,
                )
                sources_failed += 1
                continue

            fetch_result = await provider.fetch_items(source, limit=per_source_limit)
            if fetch_result.is_err():
                logger.warning(
                    "Failed fetching financial news from %s: %s",
                    source.name,
                    fetch_result.unwrap_err().message,
                )
                sources_failed += 1
                continue

            sources_processed += 1
            for item in fetch_result.unwrap():
                if not is_relevant_financial_item(
                    item.title, item.summary, item.source_type
                ):
                    items_skipped += 1
                    continue

                category = categorize_news_item(item.title, item.summary)
                impact_line = build_impact_line(item, category)
                expires_at = item.published_at + timedelta(days=self._ttl_days)

                if (
                    item.source_type == NewsSourceType.CREATOR
                    and category != FinancialNewsCategory.GENERAL
                ):
                    link_res = self._repository.find_linkable_official_brief(
                        category=category,
                        published_at=item.published_at,
                        window_days=self._link_window_days,
                        now=ref_now,
                        creator_video_url=item.url,
                    )
                    if link_res.is_ok() and link_res.unwrap() is not None:
                        target_brief = link_res.unwrap()
                        if target_brief is not None and target_brief.id is not None:
                            attach_res = self._repository.attach_creator_analysis(
                                brief_id=target_brief.id,
                                creator_name=item.source_name,
                                video_title=item.title,
                                video_url=item.url,
                            )
                            if attach_res.is_ok():
                                briefs_linked += 1
                                continue

                if item.source_type == NewsSourceType.OFFICIAL:
                    brief = FinancialBrief(
                        external_id=item.external_id,
                        category=category,
                        headline=item.title[:200],
                        impact_line=impact_line[:280],
                        official_source_name=item.source_name,
                        official_url=item.url,
                        published_at=item.published_at,
                        expires_at=expires_at,
                    )
                else:
                    brief = FinancialBrief(
                        external_id=item.external_id,
                        category=category,
                        headline=item.title[:200],
                        impact_line=impact_line[:280],
                        creator_name=item.source_name,
                        creator_video_title=item.title,
                        creator_video_url=item.url,
                        published_at=item.published_at,
                        expires_at=expires_at,
                    )

                upsert_res = self._repository.upsert_brief(brief)
                if upsert_res.is_err():
                    logger.warning(
                        "Failed persisting brief %s: %s",
                        item.external_id,
                        upsert_res.unwrap_err().message,
                    )
                    items_skipped += 1
                    continue

                _, created = upsert_res.unwrap()
                if created:
                    briefs_created += 1
                else:
                    briefs_updated += 1

        return Ok(
            IngestionSummary(
                sources_processed=sources_processed,
                sources_failed=sources_failed,
                briefs_created=briefs_created,
                briefs_updated=briefs_updated,
                briefs_linked=briefs_linked,
                items_skipped=items_skipped,
            )
        )

    def get_active_briefs(
        self,
        familia_id: int,
        now: datetime | None = None,
        limit: int = 3,
        category: FinancialNewsCategory | None = None,
    ) -> Result[list[FinancialBrief], AppError]:
        """Return active, non-dismissed financial briefs for a family."""
        res = self._repository.list_active_briefs(
            familia_id=familia_id,
            now=now,
            limit=limit,
            category=category,
        )
        if res.is_err():
            return Err(res.unwrap_err())
        return Ok(res.unwrap())

    def dismiss_brief(
        self,
        familia_id: int,
        brief_id: int,
    ) -> Result[None, AppError]:
        """Dismiss a financial brief for a specific family."""
        res = self._repository.dismiss_brief(familia_id=familia_id, brief_id=brief_id)
        if res.is_err():
            return Err(res.unwrap_err())
        return Ok(None)

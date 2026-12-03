"""Unit tests for financial news models, repository, and curation service."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timedelta
from typing import Any, cast

import pytest
from pydantic import ValidationError as PydanticValidationError
from result import Err, Ok, Result
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from database.base import Base
from database.financial_news_tables import (
    FamilyBriefDismissalTable,
    FinancialBriefTable,
    NewsSourceTable,
)
from database.tables import FamiliaTable
from models.errors import AppError
from models.financial_news_model import (
    FinancialBrief,
    FinancialNewsCategory,
    NewsSource,
    NewsSourceType,
    RawNewsItem,
)
from repositories.financial_news_repository import FinancialNewsRepository
from services.domain.financial_news_service import (
    FinancialNewsService,
    categorize_news_item,
    is_relevant_financial_item,
)


class _StubNewsProvider:
    def __init__(self, outcome: Result[list[RawNewsItem], AppError]) -> None:
        self._outcome = outcome

    async def fetch_items(
        self,
        source: NewsSource,
        limit: int = 10,
    ) -> Result[list[RawNewsItem], AppError]:
        if self._outcome.is_err():
            return self._outcome
        return Ok(self._outcome.unwrap()[:limit])


@pytest.fixture
def sqlite_session() -> Generator[Session, None, None]:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=cast(
            Any,
            [
                FamiliaTable.__table__,
                NewsSourceTable.__table__,
                FinancialBriefTable.__table__,
                FamilyBriefDismissalTable.__table__,
            ],
        ),
    )
    local_session = sessionmaker(bind=engine)
    session = local_session()
    session.add(FamiliaTable(id=1, nombre="Familia Uno"))
    session.add(FamiliaTable(id=2, nombre="Familia Dos"))
    session.commit()

    yield session
    session.close()


def test_financial_brief_validation_enforces_attribution_urls_and_window() -> None:
    base_published = datetime(2026, 12, 1, 12, 0)
    base_expires = datetime(2026, 12, 15, 12, 0)

    with pytest.raises(PydanticValidationError):
        FinancialBrief(
            external_id="missing-urls",
            headline="Sin links",
            impact_line="Debe fallar sin fuentes",
            published_at=base_published,
            expires_at=base_expires,
        )

    with pytest.raises(PydanticValidationError):
        FinancialBrief(
            external_id="creator-no-name",
            headline="Video sin canal",
            impact_line="Debe exigir creator_name",
            creator_video_url="https://www.youtube.com/watch?v=ylKH1ra287A",
            published_at=base_published,
            expires_at=base_expires,
        )

    with pytest.raises(PydanticValidationError):
        FinancialBrief(
            external_id="official-no-name",
            headline="Comunicado sin organismo",
            impact_line="Debe exigir official_source_name",
            official_url="https://www.gub.uy/sucive",
            published_at=base_published,
            expires_at=base_expires,
        )

    with pytest.raises(PydanticValidationError):
        FinancialBrief(
            external_id="expired-window",
            headline="Ventana inválida",
            impact_line="expires_at igual a published_at",
            official_source_name="SUCIVE",
            official_url="https://www.gub.uy/sucive",
            published_at=base_published,
            expires_at=base_published,
        )

    with pytest.raises(PydanticValidationError):
        FinancialBrief(
            external_id="unsafe-scheme",
            headline="URL insegura",
            impact_line="Debe rechazar javascript:",
            official_source_name="SUCIVE",
            official_url="javascript:alert(1)",
            published_at=base_published,
            expires_at=base_expires,
        )


@pytest.mark.parametrize(
    ("title", "summary", "expected_category"),
    [
        (
            "Sucive 2027: la patente no sube",
            "El Congreso de Intendentes definió aforos vehiculares.",
            FinancialNewsCategory.PATENTE,
        ),
        (
            "DGI confirma vencimientos de IRPF y declaración jurada",
            "",
            FinancialNewsCategory.IMPUESTOS,
        ),
        (
            "El dólar interbancario bajó según datos del BCU",
            "Cotización de cierre en pesos uruguayos.",
            FinancialNewsCategory.DOLAR,
        ),
        (
            "UTE y OSE ajustan tarifas de enero",
            "Cambios en consumo residencial.",
            FinancialNewsCategory.TARIFAS,
        ),
        (
            "Cómo calcular el aguinaldo de diciembre",
            "Consejo de salarios y laudos vigentes.",
            FinancialNewsCategory.SALARIOS,
        ),
        (
            "Rendimiento de letras de regulación monetaria y plazo fijo",
            "Opciones de ahorro en UI.",
            FinancialNewsCategory.AHORRO,
        ),
        (
            "¿Te va a alcanzar con tu jubilación?",
            "Análisis del sistema previsional y AFAP.",
            FinancialNewsCategory.SALARIOS,
        ),
        (
            "En qué invertir desde Uruguay",
            "Estrategias de inversión para principiantes.",
            FinancialNewsCategory.AHORRO,
        ),
        (
            "Dólar a 41, inflación al 5% y tasa BCU",
            "Impacto en precios locales.",
            FinancialNewsCategory.DOLAR,
        ),
        (
            "Ajuste salarial: cómo queda el salario real en 2027",
            "",
            FinancialNewsCategory.SALARIOS,
        ),
        (
            "Jubilación: el valor real de tu AFAP",
            "",
            FinancialNewsCategory.SALARIOS,
        ),
        (
            "UTE sube tarifas: el impacto real en tu factura",
            "",
            FinancialNewsCategory.TARIFAS,
        ),
        ("Dólar y reservas", "", FinancialNewsCategory.DOLAR),
        ("Dolar interbancario", "", FinancialNewsCategory.DOLAR),
        ("Operativa en USD", "", FinancialNewsCategory.DOLAR),
        ("Tipo de cambio en Uruguay", "", FinancialNewsCategory.DOLAR),
        ("Cotización de monedas", "", FinancialNewsCategory.DOLAR),
        ("Cotización del dólar hoy", "", FinancialNewsCategory.DOLAR),
        ("BCU anuncia medidas", "", FinancialNewsCategory.DOLAR),
        ("Real brasileño frente al peso", "", FinancialNewsCategory.DOLAR),
    ],
)
def test_categorize_news_item_matches_uruguayan_domains(
    title: str,
    summary: str,
    expected_category: FinancialNewsCategory,
) -> None:
    assert categorize_news_item(title, summary) == expected_category


def test_relevance_filter_skips_offtopic_creator_videos_but_keeps_official() -> None:
    assert (
        is_relevant_financial_item(
            "Vlog de viaje por la costa",
            "Recorriendo playas este fin de semana",
            NewsSourceType.CREATOR,
        )
        is False
    )
    assert (
        is_relevant_financial_item(
            "Finanzas personales y presupuesto en Uruguay",
            "Cómo organizar tarjetas y cuotas",
            NewsSourceType.CREATOR,
        )
        is True
    )
    assert (
        is_relevant_financial_item(
            "Comunicado institucional de cierre anual",
            "",
            NewsSourceType.OFFICIAL,
        )
        is True
    )
    assert (
        is_relevant_financial_item(
            "Palabras del ministro en el 30 aniversario de Uruguay XXI",
            "Acto protocolar institucional.",
            NewsSourceType.OFFICIAL,
        )
        is False
    )
    assert (
        is_relevant_financial_item(
            "Patrones oscuros en el comercio electrónico",
            "Recomendaciones oficiales para consumidores.",
            NewsSourceType.OFFICIAL,
        )
        is True
    )


@pytest.mark.asyncio
async def test_sync_all_sources_deduplicates_and_links_matching_creator_video(
    sqlite_session: Session,
) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    repo.upsert_source(
        NewsSource(
            name="SUCIVE / Congreso",
            source_type=NewsSourceType.OFFICIAL,
            feed_url="https://www.gub.uy/sucive/rss.xml",
        )
    )
    repo.upsert_source(
        NewsSource(
            name="Finanzas Uruguay YT",
            source_type=NewsSourceType.CREATOR,
            feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef",
        )
    )
    sqlite_session.commit()

    now = datetime(2026, 12, 1, 18, 0)
    official_item = RawNewsItem(
        external_id="sucive-2027-01",
        source_name="SUCIVE / Congreso",
        source_type=NewsSourceType.OFFICIAL,
        title="SUCIVE 2027 congela la patente nominal de rodados",
        summary="Los vehículos mantienen el monto nominal en pesos respecto a 2026.",
        url="https://www.gub.uy/sucive/patente-2027",
        published_at=datetime(2026, 11, 30, 14, 0),
    )
    creator_matching = RawNewsItem(
        external_id="yt:ylKH1ra287A",
        source_name="Finanzas Uruguay YT",
        source_type=NewsSourceType.CREATOR,
        title="Sucive 2027: la patente no sube, pero el dólar y tu auto bajaron",
        summary="Análisis práctico sobre cuánto pesa la patente frente al valor real.",
        url="https://www.youtube.com/watch?v=ylKH1ra287A",
        published_at=datetime(2026, 12, 1, 15, 0),
    )
    creator_offtopic = RawNewsItem(
        external_id="yt:offtopic01",
        source_name="Finanzas Uruguay YT",
        source_type=NewsSourceType.CREATOR,
        title="Unboxing micrófono nuevo para el estudio",
        summary="Probando equipo de grabación.",
        url="https://www.youtube.com/watch?v=offtopic01",
        published_at=datetime(2026, 12, 1, 12, 0),
    )

    service = FinancialNewsService(
        repository=repo,
        providers={
            NewsSourceType.OFFICIAL: _StubNewsProvider(Ok([official_item])),
            NewsSourceType.CREATOR: _StubNewsProvider(
                Ok([creator_matching, creator_offtopic])
            ),
        },
    )

    first_run = await service.sync_all_sources(now=now)
    sqlite_session.commit()

    assert first_run.is_ok()
    summary_1 = first_run.unwrap()
    assert summary_1.sources_processed == 2
    assert summary_1.sources_failed == 0
    assert summary_1.briefs_created == 1
    assert summary_1.briefs_linked == 1
    assert summary_1.items_skipped == 1

    active_res = service.get_active_briefs(familia_id=1, now=now)
    assert active_res.is_ok()
    briefs = active_res.unwrap()
    assert len(briefs) == 1
    assert briefs[0].official_source_name == "SUCIVE / Congreso"
    assert briefs[0].official_url == "https://www.gub.uy/sucive/patente-2027"
    assert briefs[0].creator_name == "Finanzas Uruguay YT"
    assert briefs[0].creator_video_url == "https://www.youtube.com/watch?v=ylKH1ra287A"

    # Re-syncing the same official item updates without creating duplicate rows
    second_run = await service.sync_all_sources(now=now)
    sqlite_session.commit()
    assert second_run.is_ok()
    assert second_run.unwrap().briefs_created == 0
    assert second_run.unwrap().briefs_updated >= 1
    assert sqlite_session.query(FinancialBriefTable).count() == 1


@pytest.mark.asyncio
async def test_creator_video_outside_category_or_window_is_not_mislinked(
    sqlite_session: Session,
) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    repo.upsert_source(
        NewsSource(
            name="SUCIVE",
            source_type=NewsSourceType.OFFICIAL,
            feed_url="https://www.gub.uy/sucive/rss.xml",
        )
    )
    repo.upsert_source(
        NewsSource(
            name="Canal Finanzas",
            source_type=NewsSourceType.CREATOR,
            feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef",
        )
    )
    sqlite_session.commit()

    now = datetime(2026, 12, 15, 12, 0)
    official_patente = RawNewsItem(
        external_id="sucive-old",
        source_name="SUCIVE",
        source_type=NewsSourceType.OFFICIAL,
        title="SUCIVE anuncia fechas de patente",
        summary="Vencimientos de enero.",
        url="https://www.gub.uy/sucive/fechas",
        published_at=datetime(2026, 12, 1, 10, 0),
    )
    creator_patente_late = RawNewsItem(
        external_id="yt:late",
        source_name="Canal Finanzas",
        source_type=NewsSourceType.CREATOR,
        title="Análisis tardío de patente SUCIVE",
        summary="Revisión a los 10 días.",
        url="https://www.youtube.com/watch?v=late0000001",
        published_at=datetime(2026, 12, 11, 10, 0),
    )
    creator_irpf = RawNewsItem(
        external_id="yt:irpf",
        source_name="Canal Finanzas",
        source_type=NewsSourceType.CREATOR,
        title="Guía de deducciones IRPF DGI",
        summary="Cómo optimizar IRPF.",
        url="https://www.youtube.com/watch?v=irpf0000001",
        published_at=datetime(2026, 12, 2, 10, 0),
    )

    service = FinancialNewsService(
        repository=repo,
        providers={
            NewsSourceType.OFFICIAL: _StubNewsProvider(Ok([official_patente])),
            NewsSourceType.CREATOR: _StubNewsProvider(
                Ok([creator_patente_late, creator_irpf])
            ),
        },
        ttl_days=30,
        link_window_days=7,
    )

    sync_res = await service.sync_all_sources(now=now)
    sqlite_session.commit()

    assert sync_res.is_ok()
    assert sync_res.unwrap().briefs_linked == 0
    assert sync_res.unwrap().briefs_created == 3
    briefs = service.get_active_briefs(familia_id=1, now=now, limit=5).unwrap()
    assert len(briefs) == 3
    official_saved = next(b for b in briefs if b.external_id == "sucive-old")
    assert official_saved.creator_video_url is None


def test_expiration_boundary_and_per_family_dismissal_isolation(
    sqlite_session: Session,
) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    service = FinancialNewsService(repository=repo, providers={})

    boundary_time = datetime(2026, 12, 15, 12, 0, 0)
    published = datetime(2026, 12, 1, 12, 0, 0)

    exact_expiring, _ = repo.upsert_brief(
        FinancialBrief(
            external_id="exp-exact",
            category=FinancialNewsCategory.DOLAR,
            headline="Expira justo ahora",
            impact_line="No debe mostrarse cuando expires_at == now.",
            official_source_name="BCU",
            official_url="https://www.bcu.gub.uy/nota-1",
            published_at=published,
            expires_at=boundary_time,
        )
    ).unwrap()
    still_valid, _ = repo.upsert_brief(
        FinancialBrief(
            external_id="exp-plus-1s",
            category=FinancialNewsCategory.PATENTE,
            headline="Sigue vigente por 1 segundo",
            impact_line="Debe mostrarse cuando expires_at > now.",
            official_source_name="SUCIVE",
            official_url="https://www.gub.uy/sucive/nota-2",
            published_at=published,
            expires_at=boundary_time + timedelta(seconds=1),
        )
    ).unwrap()
    sqlite_session.commit()

    assert exact_expiring.id is not None
    assert still_valid.id is not None

    fam1_before = service.get_active_briefs(familia_id=1, now=boundary_time).unwrap()
    assert [b.external_id for b in fam1_before] == ["exp-plus-1s"]

    assert service.dismiss_brief(familia_id=1, brief_id=still_valid.id).is_ok()
    # Idempotent second dismissal
    assert service.dismiss_brief(familia_id=1, brief_id=still_valid.id).is_ok()
    sqlite_session.commit()

    fam1_after = service.get_active_briefs(familia_id=1, now=boundary_time).unwrap()
    fam2_after = service.get_active_briefs(familia_id=2, now=boundary_time).unwrap()
    assert fam1_after == []
    assert [b.external_id for b in fam2_after] == ["exp-plus-1s"]


@pytest.mark.asyncio
async def test_sync_continues_when_one_source_fails(sqlite_session: Session) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    repo.upsert_source(
        NewsSource(
            name="BCU caído",
            source_type=NewsSourceType.OFFICIAL,
            feed_url="https://www.bcu.gub.uy/broken.xml",
        )
    )
    repo.upsert_source(
        NewsSource(
            name="Canal Activo",
            source_type=NewsSourceType.CREATOR,
            feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef",
        )
    )
    sqlite_session.commit()

    creator_item = RawNewsItem(
        external_id="yt:ok1",
        source_name="Canal Activo",
        source_type=NewsSourceType.CREATOR,
        title="Dólar BCU y ahorro en UI",
        summary="Comparativa para familias uruguayas.",
        url="https://www.youtube.com/watch?v=ok100000001",
        published_at=datetime(2026, 12, 1, 10, 0),
    )
    service = FinancialNewsService(
        repository=repo,
        providers={
            NewsSourceType.OFFICIAL: _StubNewsProvider(Err(AppError("HTTP 503"))),
            NewsSourceType.CREATOR: _StubNewsProvider(Ok([creator_item])),
        },
    )

    result = await service.sync_all_sources(now=datetime(2026, 12, 1, 12, 0))
    sqlite_session.commit()

    assert result.is_ok()
    summary = result.unwrap()
    assert summary.sources_failed == 1
    assert summary.sources_processed == 1
    assert summary.briefs_created == 1


def test_ensure_default_sources_seeds_once_and_preserves_existing_state(
    sqlite_session: Session,
) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    service = FinancialNewsService(repository=repo, providers={})

    first_seed = service.ensure_default_sources()
    sqlite_session.commit()
    assert first_seed.is_ok()
    assert first_seed.unwrap() == 3
    assert sqlite_session.query(NewsSourceTable).count() == 3

    # Deactivate one source and verify re-running does not overwrite or duplicate
    first_source = sqlite_session.query(NewsSourceTable).first()
    assert first_source is not None
    first_source.active = False
    sqlite_session.commit()

    second_seed = service.ensure_default_sources()
    assert second_seed.is_ok()
    assert second_seed.unwrap() == 0
    assert sqlite_session.query(NewsSourceTable).count() == 3
    assert len(repo.list_active_sources().unwrap()) == 2


def test_active_briefs_apply_category_filter_before_limit(
    sqlite_session: Session,
) -> None:
    repo = FinancialNewsRepository(sqlite_session)
    service = FinancialNewsService(repository=repo, providers={})
    now = datetime(2026, 12, 15, 12, 0)

    for index in range(16):
        category = (
            FinancialNewsCategory.PATENTE
            if index < 14
            else FinancialNewsCategory.AHORRO
        )
        published_at = now - timedelta(hours=index)
        repo.upsert_brief(
            FinancialBrief(
                external_id=f"category-limit-{index}",
                category=category,
                headline=f"Brief {index}",
                impact_line="Resumen financiero para la familia.",
                official_source_name="MEF Uruguay",
                official_url=f"https://www.gub.uy/mef/brief-{index}",
                published_at=published_at,
                expires_at=now + timedelta(days=14),
            )
        ).unwrap()
    sqlite_session.commit()

    unfiltered = service.get_active_briefs(familia_id=1, now=now, limit=12).unwrap()
    ahorro = service.get_active_briefs(
        familia_id=1,
        now=now,
        limit=12,
        category=FinancialNewsCategory.AHORRO,
    ).unwrap()

    assert len(unfiltered) == 12
    assert all(brief.category == FinancialNewsCategory.PATENTE for brief in unfiltered)
    assert [brief.external_id for brief in ahorro] == [
        "category-limit-14",
        "category-limit-15",
    ]

"""
S1 (round 3): las superficies de moneda del hogar deben llevar la moneda.

Defectos verificados por el juez B (Judgment Day round 2):

- JD-B-001: `HouseholdController.record_settlement` emitía SETTLEMENT_CREADO
  solo con `monto`, sin currency, y `HouseholdMemoryHandler` persistía el
  texto "La familia X le pagó 50 ..." — un pago de 50 USD quedaba
  indistinguible de 50 UYU en la memoria vectorial. El handler hermano de
  gastos compartidos (household_memory_handler.py, contenido del
  SHARED_EXPENSE_LINK_CREADO) ya incluye la moneda tras el monto: misma
  convención. El payload ahora lleva `currency`; si el campo falta (evento
  legado), el handler trata el monto como UYU sin crashear.

- JD-B-006: las tarjetas por moneda del dashboard renderizaban TODAS las
  monedas con prefijo `$` ("USD — Balance: $ -50.00"). Convención de la
  app: UYU con `$`, USD como "USD 100.00"
  (services/infrastructure/formatters.py). La lógica vive en el helper puro
  `format_card_amount` de la vista; este test lo prueba a nivel unitario y
  que la vista lo use en las tarjetas.

Cableado de eventos igual que production (main.py): el handler se suscribe
en el constructor al EventSystem y el controller dispara sobre el MISMO
bus; acá se usa una instancia fresca del bus para aislar el test del
singleton global. El embedding es un doble que captura el texto (ese texto
ES el contenido que se persistiría en la memoria vectorial).
"""

from __future__ import annotations

import asyncio
import inspect
import time
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from result import Ok

from controllers.household_controller import HouseholdController
from core.events import Event, EventSystem, EventType
from services.ai import household_memory_handler
from services.ai.household_memory_handler import HouseholdMemoryHandler

FECHA = date(2026, 6, 1)


class _EmbeddingFalso:
    """Captura el texto que se enviaría a embeber (= texto de memoria)."""

    def __init__(self) -> None:
        self.textos: list[str] = []

    async def generar_embedding(self, content: str) -> Ok:
        self.textos.append(content)
        return Ok([0.1] * 768)


class _UnitOfWorkFalso:
    """UnitOfWork de test: sesión mock, sin tocar la BD real.

    El handler crea su propia UnitOfWork (en producción SessionLocal);
    acá se sustituye por un doble para que el test no escriba fuera de la
    transacción de rollback de db_session.
    """

    def __init__(self, *_args, **_kwargs) -> None:
        self.session = MagicMock()
        self.session.execute.return_value.fetchone.return_value = (1,)

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False


async def _esperar(cond, mensaje: str, timeout: float = 2.0) -> None:
    """Drena las tareas fire-and-forget del EventSystem."""
    fin = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > fin:
            pytest.fail(mensaje)
        await asyncio.sleep(0.01)


@pytest.fixture
def wiring(monkeypatch, db_session, setup_test_data):
    """Cableado como production (main.py) sobre un bus aislado."""
    bus = EventSystem()
    monkeypatch.setattr(household_memory_handler, "event_system", bus)
    monkeypatch.setattr(household_memory_handler, "UnitOfWork", _UnitOfWorkFalso)

    embedding = _EmbeddingFalso()
    handler = HouseholdMemoryHandler(embedding)

    eventos: list[Event] = []

    async def espia(event: Event) -> None:
        eventos.append(event)

    bus.subscribe(EventType.SETTLEMENT_CREADO, espia)

    fid_1 = setup_test_data["familia_id_1"]
    fid_2 = setup_test_data["familia_id_2"]
    ctrl_1 = HouseholdController(
        session=db_session, familia_id=fid_1, event_system=bus
    )
    res = ctrl_1.create_household("Hogar Currency Surfaces")
    assert isinstance(res, Ok), f"create_household falló: {res}"
    inv = ctrl_1.create_invitation()
    assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
    join = HouseholdController(
        session=db_session, familia_id=fid_2, event_system=bus
    ).accept_invitation(inv.ok().token)
    assert isinstance(join, Ok), f"accept_invitation falló: {join}"
    ctrl_2 = HouseholdController(
        session=db_session, familia_id=fid_2, event_system=bus
    )

    return SimpleNamespace(
        bus=bus,
        embedding=embedding,
        handler=handler,
        eventos=eventos,
        ctrl_1=ctrl_1,
        ctrl_2=ctrl_2,
        fid_1=fid_1,
        fid_2=fid_2,
    )


class TestSettlementEventoYMemoria:
    """JD-B-001: el evento y el texto de memoria llevan la moneda."""

    async def test_evento_settlement_creado_lleva_currency(self, wiring):
        """El payload del evento incluye currency (antes solo llevaba monto)."""
        res = wiring.ctrl_2.record_settlement(
            wiring.fid_1, Decimal("50"), FECHA, currency="USD"
        )
        assert isinstance(res, Ok), f"record_settlement falló: {res}"

        await _esperar(
            lambda: wiring.eventos,
            "el evento SETTLEMENT_CREADO nunca llegó al spy del bus",
        )
        assert len(wiring.eventos) == 1
        ev = wiring.eventos[0]
        assert ev.type is EventType.SETTLEMENT_CREADO
        assert ev.data["monto"] == 50.0
        # RED: KeyError 'currency' — el payload no lo llevaba
        assert ev.data["currency"] == "USD"

    async def test_memory_text_usd_lleva_moneda(self, wiring):
        """Texto exacto de memoria para un pago de 50 USD (con '50.0 USD')."""
        res = wiring.ctrl_2.record_settlement(
            wiring.fid_1, Decimal("50"), FECHA, currency="USD"
        )
        assert isinstance(res, Ok), f"record_settlement falló: {res}"

        await _esperar(
            lambda: wiring.embedding.textos,
            "HouseholdMemoryHandler no procesó el evento",
        )
        esperado = (
            "Se registró un pago/liquidación (settlement) en el hogar "
            f"{res.ok().household_id}. La familia {wiring.fid_2} le pagó "
            f"50.0 USD a la familia {wiring.fid_1}."
        )
        # RED: el texto real es "le pagó 50.0 a la familia ..." (sin moneda)
        assert wiring.embedding.textos == [esperado]

    async def test_memory_text_uyu_lleva_moneda(self, wiring):
        """Texto exacto de memoria para un pago de 50 UYU (default del param)."""
        res = wiring.ctrl_2.record_settlement(wiring.fid_1, Decimal("50"), FECHA)
        assert isinstance(res, Ok), f"record_settlement falló: {res}"
        assert res.ok().currency == "UYU"

        await _esperar(
            lambda: wiring.embedding.textos,
            "HouseholdMemoryHandler no procesó el evento",
        )
        esperado = (
            "Se registró un pago/liquidación (settlement) en el hogar "
            f"{res.ok().household_id}. La familia {wiring.fid_2} le pagó "
            f"50.0 UYU a la familia {wiring.fid_1}."
        )
        # RED: el texto real es "le pagó 50.0 a la familia ..." (sin moneda)
        assert wiring.embedding.textos == [esperado]

    async def test_handler_evento_legado_sin_currency_es_uyu(self, wiring):
        """Evento legado SIN el campo currency → se trata como UYU, sin crash."""
        ev = Event(
            type=EventType.SETTLEMENT_CREADO,
            familia_id=wiring.fid_2,
            data={
                "household_id": 1,
                "payer_familia_id": wiring.fid_2,
                "recipient_familia_id": wiring.fid_1,
                "monto": 250.0,
                # sin currency: payload anterior a este fix
            },
        )
        await wiring.handler.handle_settlement_creado(ev)

        assert len(wiring.embedding.textos) == 1
        esperado = (
            "Se registró un pago/liquidación (settlement) en el hogar 1. "
            f"La familia {wiring.fid_2} le pagó 250.0 UYU a la familia "
            f"{wiring.fid_1}."
        )
        # RED: el texto real es "le pagó 250.0 a la familia ..." (sin moneda)
        assert wiring.embedding.textos[0] == esperado


class TestFormatoTarjetasPorMoneda:
    """JD-B-006: UYU con `$`, otras monedas con su código ISO, jamás `$`."""

    def test_format_card_amount_uyu_usd(self):
        from views.pages.household_dashboard_view import format_card_amount

        # UYU conserva el `$` de siempre (2 decimales, como en la ronda 2)
        assert format_card_amount(Decimal("1500"), "UYU") == "$ 1500.00"
        assert format_card_amount(Decimal("-1500"), "UYU") == "$ -1500.00"
        # USD NUNCA con `$`: código ISO, como en el resto de la app
        # ("USD 100.00", ver services/infrastructure/formatters.py)
        # RED: ImportError/AttributeError — el helper no existía aún
        assert format_card_amount(Decimal("-50"), "USD") == "USD -50.00"
        assert format_card_amount(Decimal("100"), "USD") == "USD 100.00"
        # case-insensitive
        assert format_card_amount(Decimal("100"), "usd") == "USD 100.00"

    def test_vista_usa_el_helper_en_las_tarjetas(self):
        """La vista usa el helper en las tarjetas, sin tag `{ccy} — ` redundante."""
        import views.pages.household_dashboard_view as vista

        src = inspect.getsource(vista)
        # las líneas llevan el monto ya autocontenido vía el helper
        # (la moneda la aporta format_card_amount, no un prefijo de texto)
        assert "Aportó: {format_card_amount(" in src
        assert "Balance: {format_card_amount(" in src
        # el tag "{ccy} — " está eliminado de las tarjetas
        assert "{ccy} — Aportó: " not in src
        assert "{ccy} — Balance: " not in src
        # y jamás `$` para USD en las líneas por moneda
        assert "— Aportó: $ " not in src
        assert "— Balance: $ " not in src
        # la línea de equivalente es SOLO UYU: su `$` se conserva
        assert "Equivalente total en UYU: $ " in src

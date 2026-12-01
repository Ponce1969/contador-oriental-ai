"""
T1 / S1-S5 — Log watcher del guardian (round 4).

Cobertura:
- S1: fuente de logs inyectada; DockerLogSource re-abre en EOF sin replay
  del historial previo al arranque.
- S2: clasificación — traceback multiline con firma = tipo de excepción (no
  el mensaje con variables interpoladas), ERROR de PostgreSQL, 5xx vs 2xx/4xx,
  WARNING de snapshot-sync vs ruido INFO.
- S3: dedupe por firma con ventana (15 min), conteo acumulado, estado en
  archivo JSON y reset al reiniciar.
- S4: contenido del mensaje de Discord y fallback sin webhook (log local).
- S5: contención de fallos (source que explota / línea malformada) y
  cableado en GuardianService sin tocar el loop de salud de contenedores.

No necesita docker, Discord ni la BD: fuente de logs inyectada (líneas
sintéticas) y un sender falso que registra las llamadas.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime

from guardian.log_watcher import (
    DEFAULT_LOG_SERVICES,
    DockerLogSource,
    LogClassifier,
    LogSeverity,
    LogWatcher,
    SignatureDeduper,
)

# ===========================================================================
# HELPERS (sin docker, sin Discord, sin BD)
# ===========================================================================


class FakeNotifier:
    """Sender falso que registra cada llamada a send_message."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str, int]] = []

    async def send_message(self, title: str, description: str, color: int) -> None:
        self.messages.append((title, description, color))


class FakeClock:
    """Reloj controlable para la ventana de dedupe."""

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# Traceback realista de una violación de FK (psycopg2) tal como lo imprime la
# app dentro del contenedor. 10 líneas: header + frames + línea de excepción.
FK_TRACEBACK = [
    "Traceback (most recent call last):",
    '  File "/app/controllers/expense_controller.py", line 150, in update_expense',
    "    result = self._repo.update(gasto)",
    '  File "/app/repositories/expense_repository.py", line 88, in update',
    "    self._session.flush()",
    '  File "/app/.venv/lib/python3.12/site-packages/sqlalchemy/orm/session.py",'
    " line 3544, in flush",
    "    self._flush()",
    '  File "/app/.venv/lib/python3.12/site-packages/sqlalchemy/engine/base.py",'
    " line 2345, in _execute_context",
    "    conn.rollback()",
    'psycopg2.errors.ForeignKeyViolation: insert or update on table "expenses" '
    'violates foreign key constraint "fk_expenses_familias" on table "familias"',
]

# Traceback largo (>10 líneas) para verificar el límite del excerpt de contexto.
LONG_TRACEBACK = [
    "Traceback (most recent call last):",
    *[
        f'  File "/app/.venv/lib/python3.12/site-packages/mod{i}.py", line {i}, in f{i}'
        for i in range(12)
    ],
    "    return inner()",
    "ValueError: boom",
]

PG_ERROR_LINE = (
    "2026-12-01 10:15:30.123 UTC [64] ERROR:  duplicate key value violates "
    'unique constraint "monthly_expense_snapshots_pkey"'
)

UVICORN_5XX = (
    'INFO:     172.18.0.4:51234 - "POST /api/expenses HTTP/1.1" 500 '
    "Internal Server Error"
)
UVICORN_2XX = "INFO:     172.18.0.4:51236 - \"GET /api/expenses HTTP/1.1\" 200 OK"
UVICORN_4XX = (
    'INFO:     172.18.0.4:51238 - "DELETE /api/expenses/9 HTTP/1.1" 404 '
    "Not Found"
)

SNAPSHOT_WARNING = (
    "2026-12-01 10:15:30,123 | WARNING | controllers.expense_controller | "
    "Fallo al resincronizar snapshot: familia=1 anio=2026 mes=6: boom"
)

NOISE_LINES = [
    'INFO:     127.0.0.1:5555 - "GET /health HTTP/1.1" 200 OK',
    "INFO:uvicorn.error:Waiting for application startup.",
    "2026-12-01 10:15:30,100 | INFO | core.router | Flet page connected",
    "INFO:     172.18.0.4:51240 - \"GET /docs HTTP/1.1\" 200 OK",
    "INFO | monitor | ✅ auditor_familiar_app: RUNNING (healthy)",
]


def classified(lines: list[str], service: str = "app") -> list:
    """Clasifica líneas y devuelve solo los eventos alertables."""
    classifier = LogClassifier()
    events = []
    for line in lines:
        event = classifier.feed(service, line)
        if event is not None:
            events.append(event)
    return events


# ===========================================================================
# S2 — CLASIFICACIÓN
# ===========================================================================


def test_traceback_multiline_firma_es_tipo_de_excepcion():
    """(S2a) El traceback se buferiza y la firma es el tipo de excepción,
    NO el mensaje con variables interpoladas."""
    events = classified(FK_TRACEBACK)

    assert len(events) == 1, f"el traceback debe producir 1 evento: {events}"
    event = events[0]
    assert event.severity is LogSeverity.ERROR
    assert event.signature == "psycopg2.errors.ForeignKeyViolation"
    # Sin contenido interpolado en la firma.
    assert "expenses" not in event.signature
    assert "fk_expenses_familias" not in event.signature
    # Contexto: primera línea = header, última = línea de excepción.
    assert event.context[0] == "Traceback (most recent call last):"
    assert event.context[-1].startswith("psycopg2.errors.ForeignKeyViolation")


def test_traceback_contexto_limitado_a_10_lineas():
    """(S2a) El excerpt de contexto tiene ~10 líneas e incluye la excepción."""
    events = classified(LONG_TRACEBACK)

    assert len(events) == 1
    context = events[0].context
    assert len(context) == 10, f"contexto debe tener 10 líneas: {len(context)}"
    assert context[0] == "Traceback (most recent call last):"
    assert context[-1] == "ValueError: boom"


def test_traceback_encadenado_firma_por_excepcion_no_por_marcador():
    """(S2a, triangulación) Tracebacks encadenados: cada línea de excepción
    cierra su bloque con el TIPO de excepción; el marcador 'During handling...'
    no genera evento ni falsa firma."""
    chained = [
        "Traceback (most recent call last):",
        '  File "/app/services/ticket_service.py", line 90, in guardar',
        "    session.commit()",
        "psycopg2.errors.OperationalError: connection to server was lost",
        "",
        "During handling of the above exception, another exception occurred:",
        "",
        "Traceback (most recent call last):",
        '  File "/app/services/ticket_service.py", line 95, in guardar',
        "    raise RuntimeError('no se pudo guardar') from exc",
        "RuntimeError: no se pudo guardar",
    ]
    events = classified(chained)

    assert [e.signature for e in events] == [
        "psycopg2.errors.OperationalError",
        "RuntimeError",
    ], f"firma por cada excepción, nunca el marcador: {events}"
    assert all("During handling" not in e.signature for e in events)


def test_postgres_error_line_se_classifica_como_error():
    """(S2b) Línea ERROR: de PostgreSQL → evento ERROR con el mensaje como
    firma."""
    events = classified([PG_ERROR_LINE], service="db")

    assert len(events) == 1
    event = events[0]
    assert event.severity is LogSeverity.ERROR
    assert "duplicate key value violates unique constraint" in event.signature
    assert event.service == "db"


def test_http_5xx_alerta_y_2xx_4xx_son_ruido():
    """(S2c) 5xx alerta; 2xx y 4xx son ruido."""
    events = classified([UVICORN_5XX])

    assert len(events) == 1, f"5xx debe alertar: {events}"
    assert events[0].severity is LogSeverity.ERROR
    assert "500" in events[0].signature
    assert "POST /api/expenses" in events[0].signature

    assert classified([UVICORN_2XX]) == [], "2xx debe ser ruido"
    assert classified([UVICORN_4XX]) == [], "4xx debe ser ruido"


def test_snapshot_sync_warning_es_warning_y_el_resto_es_ruido():
    """(S2d/e) La línea warning de snapshot-sync es WARNING; INFO, health y
    Flet chatter son ruido y no se guardan."""
    events = classified([SNAPSHOT_WARNING])

    assert len(events) == 1
    assert events[0].severity is LogSeverity.WARNING
    assert events[0].signature == "Fallo al resincronizar snapshot"
    # Sin contenido interpolado (familia/anio/mes) en la firma.
    assert "familia=1" not in events[0].signature

    assert classified(NOISE_LINES) == [], "todo lo demás debe ser ruido"
    # Un WARNING que no es del sync de snapshots también es ruido (S2e).
    assert classified(["WARNING:root:algo totalmente distinto"]) == []


# ===========================================================================
# S3 — DEDUPE POR FIRMA CON VENTANA
# ===========================================================================


def test_dedupe_primera_alerta_luego_suprime_y_cuenta():
    """(S3) Primera ocurrencia alerta de inmediato; repeticiones dentro de la
    ventana se suprimen y se acumulan."""
    clock = FakeClock()
    deduper = SignatureDeduper(window_seconds=900, state_path=None, clock=clock)

    assert deduper.register("sig-a") == (True, 1), "la primera debe alertar"
    for _ in range(3):
        assert deduper.register("sig-a") == (False, 0), "repeticiones suprimidas"
    # Diferente firma no se ve afectada.
    assert deduper.register("sig-b") == (True, 1)


def test_dedupe_ventana_expira_realerta_con_acumulado():
    """(S3) Dentro de la ventana (incluso en el borde) se suprime; al expirar
    la ventana la próxima alerta reporta el conteo acumulado."""
    clock = FakeClock()
    deduper = SignatureDeduper(window_seconds=900, state_path=None, clock=clock)

    deduper.register("sig")  # alerta #1
    deduper.register("sig")  # suprimida
    deduper.register("sig")  # suprimida

    clock.advance(899)  # todavía dentro de la ventana (borde inferior)
    assert deduper.register("sig") == (False, 0)

    clock.advance(1)  # ahora exactamente 900s desde la última alerta → expira
    assert deduper.register("sig") == (True, 4), (
        "al expirar debe alertar con las ocurrencias acumuladas"
    )

    # El ciclo se reinicia: nada acumulado desde la nueva alerta.
    assert deduper.register("sig") == (False, 0)
    clock.advance(900)
    assert deduper.register("sig") == (True, 2)


def test_dedupe_estado_json_y_reset_en_restart(tmp_path):
    """(S3) Estado en archivo JSON {signature -> last_alert_ts, count,
    first_seen} y reset al reiniciar (no se carga el estado previo)."""
    state_file = tmp_path / "log_alert_state.json"
    clock = FakeClock()

    deduper = SignatureDeduper(
        window_seconds=900, state_path=state_file, clock=clock
    )
    deduper.register("sig-a")
    deduper.register("sig-a")
    deduper.register("sig-a")

    data = json.loads(state_file.read_text(encoding="utf-8"))
    assert "sig-a" in data
    entry = data["sig-a"]
    assert set(entry) == {"last_alert_ts", "count", "first_seen"}
    assert entry["count"] == 2, "2 repeticiones suprimidas acumuladas"
    assert entry["last_alert_ts"] == clock.now
    assert entry["first_seen"] == clock.now

    # Restart: un deduper nuevo sobre el mismo archivo arranca de cero.
    fresh = SignatureDeduper(
        window_seconds=900, state_path=state_file, clock=clock
    )
    assert fresh.register("sig-a") == (True, 1), "el estado debe resetearse"


# ===========================================================================
# S4 — CONTENIDO DE LA ALERTA Y FALLBACK SIN WEBHOOK
# ===========================================================================


async def test_alerta_contiene_servicio_severidad_firma_conteo_hora_contexto():
    """(S4) El mensaje de Discord incluye servicio, severidad, firma, conteo,
    timestamp y el excerpt de contexto."""
    notifier = FakeNotifier()
    clock = FakeClock()
    deduper = SignatureDeduper(window_seconds=900, state_path=None, clock=clock)
    watcher = LogWatcher(
        lambda: _empty_source(), notifier=notifier, deduper=deduper
    )

    for line in FK_TRACEBACK:
        await watcher.handle_line("app", line)

    assert len(notifier.messages) == 1, "la primera ocurrencia debe alertar"
    title, description, color = notifier.messages[0]
    assert "app" in title
    assert color == 0xFF0000, "los errores van en rojo"

    assert "**Servicio:** app" in description
    assert "**Severidad:** ERROR" in description
    assert "**Firma:** psycopg2.errors.ForeignKeyViolation" in description
    assert "**Ocurrencias:** 1" in description
    assert "**Hora:**" in description
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", description)
    assert "Traceback (most recent call last):" in description
    assert "expense_controller.py" in description, "falta el excerpt de contexto"

    # Repetición dentro de la ventana → suprimida, sin segundo mensaje.
    for line in FK_TRACEBACK:
        await watcher.handle_line("app", line)
    assert len(notifier.messages) == 1, "la repetición debe suprimirse"

    # Expira la ventana → la próxima alerta reporta el conteo acumulado.
    clock.advance(900)
    for line in FK_TRACEBACK:
        await watcher.handle_line("app", line)
    assert len(notifier.messages) == 2
    _, description2, _ = notifier.messages[1]
    assert "**Ocurrencias:** x2 desde la última alerta" in description2


async def test_alerta_warning_usa_color_amarillo():
    """(S4) Las líneas WARNING (snapshot-sync) se envían en amarillo."""
    notifier = FakeNotifier()
    watcher = LogWatcher(
        lambda: _empty_source(),
        notifier=notifier,
        deduper=SignatureDeduper(window_seconds=900, state_path=None),
    )

    await watcher.handle_line("app", SNAPSHOT_WARNING)

    assert len(notifier.messages) == 1
    title, description, color = notifier.messages[0]
    assert color == 0xFFA500, "los warnings van en amarillo"
    assert "⚠️" in title
    assert "**Severidad:** WARNING" in description
    assert "Fallo al resincronizar snapshot" in description


async def test_sin_webhook_loguea_localmente_y_no_crash(caplog):
    """(S4) Sin webhook configurado → log local, nunca excepción."""
    watcher = LogWatcher(
        lambda: _empty_source(),
        notifier=None,
        deduper=SignatureDeduper(window_seconds=900, state_path=None),
    )

    with caplog.at_level(logging.WARNING, logger="guardian.log_watcher"):
        # No debe lanzar.
        await watcher.handle_line("app", PG_ERROR_LINE)
        await watcher.handle_line("app", SNAPSHOT_WARNING)

    assert len(caplog.records) == 2, "ambas alertas deben loguearse localmente"
    assert all(r.levelno >= logging.WARNING for r in caplog.records)
    assert "duplicate key" in caplog.text


# ===========================================================================
# S1/S5 — FUENTE, EOF Y CONTENCIÓN
# ===========================================================================


async def _empty_source():
    """Fuente sintética vacía (para tests que llaman handle_line directo)."""
    return
    yield  # pragma: no cover — hace que sea un async generator


def test_default_services_incluye_app_db_ocr_voice_y_excluye_guardian():
    """(S1) La fuente de producción cola app/db/ocr_api/voice_api; el propio
    guardian está excluido."""
    assert "auditor_familiar_guardian" not in DEFAULT_LOG_SERVICES
    assert DEFAULT_LOG_SERVICES == (
        "auditor_familiar_app",
        "auditor_familiar_db",
        "auditor_familiar_ocr_api",
        "auditor_familiar_voice_api",
    )


async def test_eof_de_la_fuente_se_reabre_no_se_abandona(caplog):
    """(S1) Una fuente que termina (EOF) se trata como error y se reabre;
    nunca se abandona en silencio."""
    calls = {"n": 0}

    def factory():
        calls["n"] += 1

        async def gen():
            yield ("app", "INFO:     127.0.0.1:1 - \"GET /health HTTP/1.1\" 200 OK")

        return gen()

    watcher = LogWatcher(
        factory,
        notifier=FakeNotifier(),
        deduper=SignatureDeduper(window_seconds=900, state_path=None),
        restart_delay=0.01,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(watcher.run_forever(stop))

    try:
        for _ in range(500):
            if calls["n"] >= 2 and "EOF" in caplog.text:
                break
            await asyncio.sleep(0.01)
        assert calls["n"] >= 2, "la fuente EOF debe reabrirse, no abandonarse"
        assert "EOF" in caplog.text, "el EOF debe registrarse como error"
        assert not task.done(), "el watcher no debe morir por un EOF"
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)


async def test_fuente_que_explota_no_mata_al_consumidor(caplog):
    """(S5) Un source que lanza excepción se registra y el watcher se
    reinicia; el proceso/consumidor sigue vivo."""
    calls = {"n": 0}

    def factory():
        calls["n"] += 1
        n = calls["n"]

        async def gen():
            if n == 1:
                raise RuntimeError("boom de la fuente")
            yield ("app", PG_ERROR_LINE)

        return gen()

    notifier = FakeNotifier()
    watcher = LogWatcher(
        factory,
        notifier=notifier,
        deduper=SignatureDeduper(window_seconds=900, state_path=None),
        restart_delay=0.01,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(watcher.run_forever(stop))

    try:
        for _ in range(500):
            if notifier.messages and "boom de la fuente" in caplog.text:
                break
            await asyncio.sleep(0.01)
        assert "boom de la fuente" in caplog.text, "el fallo debe loguearse"
        assert len(notifier.messages) >= 1, (
            "tras el fallo el watcher debe seguir procesando (reinicio)"
        )
        assert not task.done(), "el watcher no debe morir por un fallo del source"
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)
    # Y la detención es limpia: await anterior no lanzó.


async def test_linea_malformada_no_detiene_al_consumidor(caplog):
    """(S5) Una línea malformada (no str) se registra y el resto sigue
    procesándose."""
    def factory():
        async def gen():
            yield ("app", b"bytes, no str")  # type: ignore[arg-type]
            yield ("app", PG_ERROR_LINE)

        return gen()

    notifier = FakeNotifier()
    watcher = LogWatcher(
        factory,
        notifier=notifier,
        deduper=SignatureDeduper(window_seconds=900, state_path=None),
        restart_delay=30.0,  # evita reintentos durante el test
    )
    stop = asyncio.Event()
    task = asyncio.create_task(watcher.run_forever(stop))

    try:
        for _ in range(500):
            if notifier.messages and "error procesando línea" in caplog.text:
                break
            await asyncio.sleep(0.01)
        assert "error procesando línea" in caplog.text, (
            "la línea malformada debe registrarse"
        )
        assert len(notifier.messages) == 1, (
            "la línea válida posterior debe procesarse igual"
        )
        assert not task.done()
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)


# --- DockerLogSource con un cliente docker falso (sin docker real) ----------


class _FakeContainer:
    def __init__(self, batches: list[list[bytes]]) -> None:
        self._batches = list(batches)
        self.opens: list[object] = []

    def logs(self, stream: bool = False, follow: bool = False, since=None):
        assert stream is True and follow is True
        self.opens.append(since)
        if self._batches:
            return iter(self._batches.pop(0))
        return iter([])


class _FakeDockerClient:
    def __init__(self, batches: dict[str, list[list[bytes]]]) -> None:
        self._containers = {name: _FakeContainer(b) for name, b in batches.items()}

        class _Containers:
            def __init__(self, mapping):
                self._mapping = mapping

            def get(self, name):
                return self._mapping[name]

        self.containers = _Containers(self._containers)

    def container(self, name: str) -> _FakeContainer:
        return self._containers[name]


async def test_docker_log_source_reabre_en_eof_sin_replay():
    """(S1) DockerLogSource cola desde el arranque (sin replay), decodifica
    bytes y re-abre el stream cuando termina (EOF)."""
    start_since = datetime.now(UTC)
    client = _FakeDockerClient(
        {"auditor_familiar_app": [[b"linea-a\n"], [b"linea-b\n"]]}
    )

    source = DockerLogSource(
        client,
        ("auditor_familiar_app",),
        since=start_since,
        reopen_delay=0.01,
    )
    got: list[tuple[str, str]] = []
    async for item in source:
        got.append(item)
        if len(got) >= 2:
            break
    source.close()

    assert got == [
        ("auditor_familiar_app", "linea-a"),
        ("auditor_familiar_app", "linea-b"),
    ]
    container = client.container("auditor_familiar_app")
    assert len(container.opens) >= 2, "el EOF debe reabrir el stream"
    assert container.opens[0] == start_since, (
        "la primera apertura debe empezar en el arranque (sin replay)"
    )
    assert container.opens[1] >= start_since, (
        "la reapertura debe partir desde ahora, no re-colar historial viejo"
    )


# ===========================================================================
# S5 — CABLEADO EN GUARDIANSERVICE
# ===========================================================================


def _guardian_module():
    """Importa guardian_service con un webhook dummy (sin Discord real)."""
    import os

    os.environ.setdefault("DISCORD_WEBHOOK_URL", "https://example.invalid/webhook")
    from guardian import guardian_service

    return guardian_service


async def test_guardian_construye_log_watcher_reutilizando_sender(monkeypatch):
    """(S5) GuardianService construye el log watcher inyectándole el MISMO
    notifier de Discord que usa para salud de contenedores."""
    gs = _guardian_module()
    monkeypatch.setattr(gs.docker, "from_env", lambda: object())

    config = gs.GuardianConfig(webhook_url="https://example.invalid/hook")
    async with gs.GuardianService(config) as svc:
        assert svc._log_watcher is not None, "el watcher debe construirse"
        assert svc._log_watcher._notifier is svc._notifier, (
            "debe reutilizar el sender de Discord existente"
        )


async def test_guardian_log_watcher_deshabilitable(monkeypatch):
    """(S5) Con LOG_WATCHER_ENABLED=false el guardian arranca sin watcher y
    sin tocar el loop de salud de contenedores."""
    gs = _guardian_module()
    monkeypatch.setattr(gs.docker, "from_env", lambda: object())

    config = gs.GuardianConfig(
        webhook_url="https://example.invalid/hook",
        log_watcher_enabled=False,
    )
    async with gs.GuardianService(config) as svc:
        assert svc._log_watcher is None
        # El monitor de contenedores sigue intacto.
        assert svc._monitor is not None

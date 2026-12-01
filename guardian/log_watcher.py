"""
Log watcher del Guardian — S1-S5 (round 4).

Cola los `docker logs` de los servicios vigilados (app, db, ocr_api,
voice_api; el propio guardian queda excluido), clasifica líneas en eventos
alertables o ruido, deduplica por firma con una ventana de tasa y envía las
alertas por el MISMO sender de Discord que usa el guardian para la salud de
contenedores.

Diseño (sigue las convenciones de guardian_service.py):
- Fuente de logs INYECTADA: un factory que devuelve un async-iterable de
  tuplas (service, line). Los tests nunca necesitan docker; la fuente de
  producción (DockerLogSource) reutiliza el acceso a docker del guardian
  (docker.from_env() + containers.get / logs).
- Configuración vía os.getenv con constantes Final (mismo estilo).
- Logging con logging.getLogger(__name__).
- El watcher se integra en el loop asyncio existente vía
  LogWatcher.run_forever(stop_event): todo fallo del source se registra y se
  reinicia con backoff; nunca propaga y nunca baja al guardian.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Final, NamedTuple

logger: Final[logging.Logger] = logging.getLogger(__name__)

# ============================================================================
# CONFIGURACIÓN (os.getenv + Final, estilo guardian_service.py)
# ============================================================================

# Ventana de dedupe en segundos (default 15 minutos, env-configurable).
LOG_WATCHER_WINDOW: Final[int] = (
    int(os.getenv("LOG_WATCHER_WINDOW_MINUTES", "15")) * 60
)
# Delay de reinicio tras un fallo del watcher (segundos).
LOG_WATCHER_RESTART_DELAY: Final[int] = int(
    os.getenv("LOG_WATCHER_RESTART_DELAY", "10")
)
# Archivo JSON de estado de dedupe (se resetea en cada arranque del guardian).
LOG_WATCHER_STATE_FILE: Final[str] = os.getenv(
    "LOG_WATCHER_STATE_FILE", "logs/log_alert_state.json"
)
# Servicios a colla: default app/db/ocr_api/voice_api (guardian excluido),
# sobrescribible con LOG_WATCHER_SERVICES="svc1,svc2,...".
DEFAULT_LOG_SERVICES: Final[tuple[str, ...]] = (
    "auditor_familiar_app",
    "auditor_familiar_db",
    "auditor_familiar_ocr_api",
    "auditor_familiar_voice_api",
)
_services_env: Final[str] = os.getenv("LOG_WATCHER_SERVICES", "")
LOG_WATCHER_SERVICES: Final[tuple[str, ...]] = (
    tuple(s.strip() for s in _services_env.split(",") if s.strip())
    if _services_env.strip()
    else DEFAULT_LOG_SERVICES
)

# Colores Discord (mismos valores que guardian_service.py; aquí en módulo
# aparte para no crear un import circular con guardian_service).
type DiscordColor = int
COLOR_RED: Final[DiscordColor] = 0xFF0000
COLOR_YELLOW: Final[DiscordColor] = 0xFFA500

# ============================================================================
# EVENTOS Y CLASIFICACIÓN (S2)
# ============================================================================

TRACEBACK_HEADER: Final[str] = "Traceback (most recent call last):"
CONTEXT_LIMIT: Final[int] = 10  # ~10 líneas de excerpt
SIGNATURE_MAX_LEN: Final[int] = 200
SNAPSHOT_SYNC_MARKER: Final[str] = "Fallo al resincronizar snapshot"
# Marcadores de traceback encadenado: no cierran el bloque.
_TRACEBACK_CONTINUATIONS: Final[tuple[str, ...]] = (
    "During handling of the above exception, another exception occurred:",
    "The above exception was the direct cause of the following exception:",
)
# Estado HTTP tras la comilla de cierre en líneas de acceso uvicorn/gunicorn.
_HTTP_STATUS_RE: Final[re.Pattern[str]] = re.compile(r'" ([1-5]\d{2})\b')
_HTTP_TARGET_RE: Final[re.Pattern[str]] = re.compile(r'"([A-Z]+) (\S+) HTTP/')
# Línea de excepción: calificado tipo antes de los dos puntos (p.ej.
# psycopg2.errors.ForeignKeyViolation: ...) o un identificador simple.
_EXCEPTION_TYPE_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z_][\w.]*(?:\.[\w]+)*)\s*:"
)
_SIMPLE_EXCEPTION_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][\w.]*$")


class LogSeverity(Enum):
    """Severidad de un evento alertable del watcher."""

    ERROR = "ERROR"
    WARNING = "WARNING"


class LogEvent(NamedTuple):
    """Evento alertable clasificado a partir de una línea de log."""

    service: str
    severity: LogSeverity
    signature: str
    context: tuple[str, ...]


def _signature_from_exception_line(exc_line: str) -> str:
    """Firma de un traceback = tipo de excepción, SIN mensaje interpolado."""
    match = _EXCEPTION_TYPE_RE.match(exc_line)
    if match:
        return match.group(1)[:SIGNATURE_MAX_LEN]
    if _SIMPLE_EXCEPTION_RE.match(exc_line):
        return exc_line[:SIGNATURE_MAX_LEN]
    # Fallback: nunca devolver el mensaje crudo con variables.
    return exc_line.split(":", 1)[0][:SIGNATURE_MAX_LEN]


class LogClassifier:
    """
    Clasifica líneas (service, line) en LogEvent o ruido (None).

    - (S2a) Tracebacks Python: buferiza desde el header hasta la línea de
      excepción; firma = tipo de excepción; contexto = primeras ~10 líneas.
    - (S2b) Líneas `ERROR:` (PostgreSQL, etc.) → ERROR, mensaje como firma.
    - (S2c) Respuestas HTTP 5xx (líneas de acceso uvicorn) → ERROR.
    - (S2d) `logger.warning` de sync de snapshots de la app → WARNING.
    - (S2e) Todo lo demás (INFO, health checks, Flet) → ruido, nunca alerta.
    """

    def __init__(self) -> None:
        self._trace: list[str] | None = None

    def feed(self, service: str, line: str) -> LogEvent | None:
        """Procesa una línea; devuelve el evento si es alertable."""
        if self._trace is not None:
            return self._feed_traceback(service, line)

        if TRACEBACK_HEADER in line:
            self._trace = [line]
            return None

        if SNAPSHOT_SYNC_MARKER in line:
            return LogEvent(
                service,
                LogSeverity.WARNING,
                SNAPSHOT_SYNC_MARKER,
                (line,),
            )

        status_match = _HTTP_STATUS_RE.search(line)
        if status_match:
            status = int(status_match.group(1))
            if 500 <= status <= 599:
                target = _HTTP_TARGET_RE.search(line)
                if target:
                    method, path = target.groups()
                    signature = f"HTTP {status} {method} {path}"
                else:
                    signature = f"HTTP {status}"
                return LogEvent(
                    service, LogSeverity.ERROR, signature[:SIGNATURE_MAX_LEN], (line,)
                )

        if "ERROR:" in line:
            message = line.split("ERROR:", 1)[1].strip() or line.strip()
            return LogEvent(
                service,
                LogSeverity.ERROR,
                message[:SIGNATURE_MAX_LEN],
                (line,),
            )

        return None

    def _feed_traceback(self, service: str, line: str) -> LogEvent | None:
        """Alimenta el búfer de traceback hasta la línea de excepción."""
        assert self._trace is not None
        self._trace.append(line)
        stripped = line.strip()

        # Líneas en blanco o indentadas (frames) siguen dentro del bloque.
        if not stripped or line[:1].isspace():
            return None
        # Traceback encadenado: el marcador no cierra el bloque.
        if stripped in _TRACEBACK_CONTINUATIONS or TRACEBACK_HEADER in line:
            return None

        # Línea de excepción: cierra el bloque.
        signature = _signature_from_exception_line(stripped)
        block = self._trace
        self._trace = None
        return LogEvent(
            service,
            LogSeverity.ERROR,
            signature,
            self._context(block),
        )

    @staticmethod
    def _context(block: list[str]) -> tuple[str, ...]:
        """Excerpt de ~10 líneas: primeras 10 + línea de excepción si quedó
        fuera."""
        if len(block) <= CONTEXT_LIMIT:
            return tuple(block)
        return tuple(block[: CONTEXT_LIMIT - 1] + [block[-1]])


# ============================================================================
# DEDUPE POR FIRMA CON VENTANA (S3)
# ============================================================================


class SignatureDeduper:
    """
    Dedupe por firma con ventana de tasa (default 15 min).

    Estado en memoria + archivo JSON {signature -> {last_alert_ts, count,
    first_seen}}. La PRIMERA ocurrencia alerta de inmediato; las repeticiones
    dentro de la ventana se suprimen y se acumulan en `count`; al expirar la
    ventana, la próxima alerta reporta el conteo acumulado. El estado se
    resetea en cada arranque del guardian (no se carga el archivo previo).
    """

    def __init__(
        self,
        *,
        window_seconds: int = LOG_WATCHER_WINDOW,
        state_path: str | Path | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._window = window_seconds
        self._clock: Callable[[], float] = clock or time.time
        self._state_path = Path(state_path) if state_path else None
        self._state: dict[str, dict[str, float | int]] = {}
        if self._state_path is not None:
            # Reset en cada arranque: el archivo refleja solo ESTA ejecución.
            self._save()

    def register(self, signature: str) -> tuple[bool, int]:
        """
        Registra una ocurrencia de `signature`.

        Returns:
            (debe_alertar, conteo_a_reportar). El conteo es 1 en la primera
            ocurrencia y (suprimidas + 1) al re-alertar tras expirar la ventana.
        """
        now = self._clock()
        entry = self._state.get(signature)

        if entry is None:
            self._state[signature] = {
                "last_alert_ts": now,
                "count": 0,
                "first_seen": now,
            }
            self._save()
            return True, 1

        if now - float(entry["last_alert_ts"]) < self._window:
            # Repetición dentro de la ventana: suprimir y acumular.
            entry["count"] = int(entry["count"]) + 1
            self._save()
            return False, 0

        # Ventana expirada: alerta con el conteo acumulado desde la última.
        count = int(entry["count"]) + 1
        entry["last_alert_ts"] = now
        entry["count"] = 0
        self._save()
        return True, count

    def _save(self) -> None:
        """Persiste el estado a JSON; un fallo de escritura nunca rompe el
        watcher (se registra y sigue)."""
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(
                json.dumps(self._state, indent=2, ensure_ascii=False),
                encoding="utf-8",
                newline="\n",
            )
        except OSError:
            logger.exception(
                "Log watcher: no se pudo escribir el estado en %s",
                self._state_path,
            )


# ============================================================================
# FUENTE DE PRODUCCIÓN: docker logs (S1)
# ============================================================================


class DockerLogSource:
    """
    Fuente de producción: cola `docker logs` de cada servicio con el mismo
    mecanismo docker del guardian (docker-py: docker.from_env(),
    containers.get, container.logs(stream=True, follow=True)).

    - Sin replay: arranca con `since` = momento de construcción del proceso;
      cada re-apertura (EOF) parte desde AHORA.
    - EOF = re-apertura (nunca abandono silencioso); errores de docker se
      registran y se reintenta con delay.
    - Implementa el seam async: async-iterar produce tuplas (service, line).
    """

    def __init__(
        self,
        client: Any,
        services: tuple[str, ...],
        *,
        since: datetime | None = None,
        reopen_delay: float = 1.0,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        self._client = client
        self._services = tuple(services)
        self._since = since or datetime.now(UTC)
        self._reopen_delay = reopen_delay
        self._stop_event = stop_event
        self._closed = False
        self._started = False
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._threads: list[threading.Thread] = []

    def __aiter__(self) -> AsyncIterator[tuple[str, str]]:
        return self._generate()

    def close(self) -> None:
        """Señala a los hilos y al generador que terminen."""
        self._closed = True

    def _stop_requested(self) -> bool:
        if self._closed:
            return True
        return self._stop_event is not None and self._stop_event.is_set()

    async def _generate(self) -> AsyncIterator[tuple[str, str]]:
        """Async generator: drena la cola que los hilos de tail llenan."""
        self._start_threads()
        while not self._stop_requested():
            try:
                item = await asyncio.to_thread(self._queue.get, True, 0.5)
            except queue.Empty:
                continue
            yield item

    def _start_threads(self) -> None:
        if self._started:
            return
        self._started = True
        for service in self._services:
            thread = threading.Thread(
                target=self._tail,
                args=(service,),
                name=f"log-watcher-tail-{service}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def _tail(self, service: str) -> None:
        """Hilo por servicio: itera el stream de docker y re-abre en EOF."""
        since = self._since
        while not self._stop_requested():
            try:
                container = self._client.containers.get(service)
                stream = container.logs(stream=True, follow=True, since=since)
                for raw in stream:
                    if self._stop_requested():
                        return
                    if isinstance(raw, bytes):
                        line = raw.decode("utf-8", errors="replace")
                    else:
                        line = str(raw)
                    self._queue.put((service, line.rstrip("\r\n")))
                # EOF: re-abrir desde ahora. Nunca abandonar en silencio.
                logger.warning(
                    "Log watcher: EOF en los logs de %s; reabriendo desde ahora",
                    service,
                )
                since = datetime.now(UTC)
                time.sleep(self._reopen_delay)
            except Exception as e:
                if self._stop_requested():
                    return
                logger.exception(
                    "Log watcher: error tayleando %s: %s", service, e
                )
                time.sleep(max(self._reopen_delay, 1.0))


# ============================================================================
# WATCHER: consume la fuente, clasifica, deduplica y alerta (S4/S5)
# ============================================================================


class LogWatcher:
    """
    Consumidor de la fuente de logs.

    - handle_line: clasifica → deduplica → alerta vía el Notifier inyectado
      (el DiscordNotifier del guardian). Sin webhook (notifier=None) loguea
      localmente y nunca lanza.
    - run_forever: supervisa la fuente. Un source que falla o termina (EOF)
      se registra y se reinicia con backoff; una línea malformada se registra
      y se sigue con la siguiente. Nunca propaga al guardian.
    """

    def __init__(
        self,
        source_factory: Callable[[], AsyncIterator[tuple[str, str]]],
        *,
        notifier: Any | None = None,
        deduper: SignatureDeduper | None = None,
        classifier: LogClassifier | None = None,
        restart_delay: float | None = None,
    ) -> None:
        self._source_factory = source_factory
        self._notifier = notifier
        self._classifier = classifier or LogClassifier()
        self._deduper = deduper or SignatureDeduper()
        self._restart_delay = (
            restart_delay
            if restart_delay is not None
            else float(LOG_WATCHER_RESTART_DELAY)
        )

    async def handle_line(self, service: str, line: str) -> None:
        """Procesa una línea: evento alertable → dedupe → alerta."""
        event = self._classifier.feed(service, line)
        if event is None:
            return

        should_alert, count = self._deduper.register(event.signature)
        if not should_alert:
            logger.info(
                "Log watcher: repetición suprimida en %s: %s",
                service,
                event.signature,
            )
            return

        await self._send_alert(event, count)

    async def _send_alert(self, event: LogEvent, count: int) -> None:
        """Envía la alerta por el sender inyectado (o loguea si no hay)."""
        title, color = self._title_and_color(event)
        description = self._build_description(event, count)

        if self._notifier is None:
            # Sin webhook configurado: log local, nunca crash (S4).
            logger.warning(
                "Log watcher [SIN DISCORD] %s | %s", title, description
            )
            return

        try:
            await self._notifier.send_message(title, description, color)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("Log watcher: error enviando alerta a Discord: %s", e)

    @staticmethod
    def _title_and_color(event: LogEvent) -> tuple[str, int]:
        if event.severity is LogSeverity.WARNING:
            return f"⚠️ Aviso de logs - {event.service}", COLOR_YELLOW
        return f"🚨 Alerta de logs - {event.service}", COLOR_RED

    @staticmethod
    def _build_description(event: LogEvent, count: int) -> str:
        """Servicio, severidad, firma, conteo, timestamp y excerpt (S4)."""
        hora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ocurrencias = (
            f"x{count} desde la última alerta" if count > 1 else "1"
        )
        contexto = "\n".join(event.context)
        return (
            f"**Servicio:** {event.service}\n"
            f"**Severidad:** {event.severity.value}\n"
            f"**Firma:** {event.signature}\n"
            f"**Ocurrencias:** {ocurrencias}\n"
            f"**Hora:** {hora}\n"
            f"**Contexto:**\n```\n{contexto}\n```"
        )

    async def run_forever(
        self, stop_event: asyncio.Event, restart_delay: float | None = None
    ) -> None:
        """
        Supervisa la fuente hasta `stop_event`.

        Contención (S5): cualquier fallo del source se registra y se reinicia
        tras `restart_delay`; un EOF se registra y se reabre; nunca propaga
        (salvo CancelledError, que es el mecanismo de apagado del guardian).
        """
        delay = restart_delay if restart_delay is not None else self._restart_delay
        while not stop_event.is_set():
            try:
                source = self._source_factory()
                async for service, line in source:
                    if stop_event.is_set():
                        break
                    try:
                        await self.handle_line(service, line)
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        logger.exception(
                            "Log watcher: error procesando línea: %s", e
                        )
                if not stop_event.is_set():
                    # EOF de la fuente: error visible, se reabre (S1).
                    logger.warning(
                        "Log watcher: la fuente de logs terminó (EOF); "
                        "se reabre (nunca abandono silencioso)"
                    )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.exception(
                    "Log watcher: la fuente de logs falló; se reinicia: %s", e
                )

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except TimeoutError:
                continue
        logger.info("Log watcher detenido")

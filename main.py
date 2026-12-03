import asyncio
import contextlib
import os
from pathlib import Path

import flet as ft
from dotenv import load_dotenv

from configs.app_config import AppConfig
from core.error_handler import GlobalErrorHandler
from core.events import EventType, event_system
from core.logger import get_logger
from core.responsive import get_device_type
from core.session_lifecycle import (
    SessionReconnectController,
    ViewInputBaseline,
    process_background_manager,
    resolve_reconnect_target,
)
from core.sqlalchemy_session import create_tables
from core.state import AppState

load_dotenv()

logger = get_logger("App")


_SECRET_KEY_DEFAULT = "CAMBIA_ESTO_genera_con_python_secrets_token_hex_32"
_secret = os.getenv("SECRET_KEY", "")
if _secret == _SECRET_KEY_DEFAULT or not _secret:
    raise ValueError(
        "SECRET_KEY no está configurado. "
        "Generá una con: python -c 'import secrets; print(secrets.token_hex(32))'"
    )


def _setup_memory_observer() -> None:
    """
    Suscribir el MemoryEventHandler al sistema de eventos.
    Esto activa la memoria vectorial automática al guardar gastos.
    Se omite silenciosamente si MEMORY_SERVICE_ENABLED=false.
    """
    if not AppConfig.MEMORY_SERVICE_ENABLED:
        logger.info(
            "[MEMORY] Servicio de memoria deshabilitado (MEMORY_SERVICE_ENABLED=false)"
        )
        return

    try:
        from core.sqlalchemy_session import get_db_session
        from repositories.memoria_repository import MemoriaRepository
        from services.ai.embedding_service import EmbeddingService
        from services.ai.ia_memory_service import IAMemoryService
        from services.ai.memory_event_handler import MemoryEventHandler

        embedding_service = EmbeddingService(
            ollama_url=AppConfig.OLLAMA_BASE_URL,
            model=AppConfig.OLLAMA_EMBEDDING_MODEL,
        )

        def _make_handler_for_familia(familia_id: int) -> MemoryEventHandler:
            with get_db_session() as session:
                repo = MemoriaRepository(session, familia_id)
                memory_service = IAMemoryService(repo, embedding_service)
                return MemoryEventHandler(memory_service)

        async def _dispatch_gasto(event):
            with get_db_session() as session:
                repo = MemoriaRepository(session, event.familia_id)
                memory_service = IAMemoryService(repo, embedding_service)
                handler = MemoryEventHandler(memory_service)
                await handler.handle(event)

        event_system.subscribe(EventType.GASTO_CREADO, _dispatch_gasto)
        logger.info("[MEMORY] Observer de gastos suscrito al EventSystem ✅")

        async def _dispatch_cuota(event):
            await _dispatch_gasto(event)

        event_system.subscribe(EventType.COMPRA_CUOTAS_CREADA, _dispatch_cuota)
        logger.info("[MEMORY] Observer de cuotas suscrito al EventSystem ✅")

        from services.ai.household_memory_handler import HouseholdMemoryHandler

        # El HouseholdMemoryHandler se suscribe automáticamente a sus eventos
        # en el constructor
        HouseholdMemoryHandler(embedding_service)

        logger.info("[MEMORY] Observer de Household suscrito al EventSystem ✅")

    except Exception as e:
        logger.warning("[MEMORY] No se pudo inicializar el observer: %s", str(e))


def _notify_reconnect_preserved(page: ft.Page) -> None:
    """Tell the user the session reconnected without losing their pending input."""
    from flet_types.flet_types import CorrectSnackBar

    with contextlib.suppress(Exception):
        page.overlay.append(
            CorrectSnackBar(
                content=ft.Text(
                    value="🔄 Sesión reconectada: no se perdió lo que estabas "
                    "escribiendo"
                ),
                open=True,
            )
        )
        page.update()


async def main(page: ft.Page):
    try:
        page.title = "Contador Oriental"
        page.window.width = 1000
        page.window.height = 700
        page.window.resizable = True
        page.theme_mode = ft.ThemeMode.LIGHT
        page.padding = 0
        page.spacing = 0

        # Configurar icono personalizado de la aplicación (formato ICO para Windows)
        page.window.icon = "assets/icon-gastos.ico"

        # Inicializar servicios globales una única vez por proceso
        from core.session import cleanup_expired_sessions
        from services.infrastructure.exchange_rate_scheduler import (
            exchange_rate_scheduler,
        )
        from services.infrastructure.financial_news_scheduler import (
            financial_news_scheduler,
        )

        def _init_db_and_memory() -> None:
            create_tables()
            logger.info("Base de datos inicializada")
            _setup_memory_observer()

        async def _session_cleanup_loop() -> None:
            while True:
                await asyncio.sleep(1800)  # cada 30 minutos
                try:
                    cleaned = cleanup_expired_sessions()
                    if cleaned:
                        logger.info(
                            "[SESSION] Cleanup: %d sesiones expiradas eliminadas",
                            cleaned,
                        )
                except Exception as exc:
                    logger.warning("[SESSION] Error en cleanup de sesiones: %s", exc)

        if process_background_manager.start_once(
            sync_initializers=[_init_db_and_memory],
            async_tasks=[
                exchange_rate_scheduler,
                financial_news_scheduler,
                _session_cleanup_loop,
            ],
            schedule_fn=lambda fn: asyncio.create_task(fn()),
        ):
            logger.info("[EXCHANGE_RATE] Scheduler de cotización iniciado")
            logger.info("[FINANCIAL_NEWS] Scheduler de noticias financieras iniciado")

        # Banner de bienvenida
        def close_welcome_banner(e):
            page.banner.open = False
            page.update()

        def go_to_family(e):
            page.banner.open = False
            router.navigate("/family")
            page.update()

        page.banner = ft.Banner(
            bgcolor=ft.Colors.BLUE_50,
            leading=ft.Icon(icon=ft.Icons.WAVING_HAND, color=ft.Colors.BLUE, size=40),
            content=ft.Row(
                controls=[
                    ft.Icon(icon=ft.Icons.INFO, color=ft.Colors.BLUE_400),
                    ft.Text(
                        value="¡Bienvenido al Auditor Familiar! "
                        "Gestiona tus finanzas de forma fácil."
                    ),
                ],
                spacing=10,
            ),
            actions=[
                ft.TextButton(
                    content=ft.Text(value="Ir a Familia"), on_click=go_to_family
                ),
                ft.TextButton(
                    content=ft.Text(value="Cerrar"), on_click=close_welcome_banner
                ),
            ],
        )

        if page.platform in (
            ft.PagePlatform.WINDOWS,
            ft.PagePlatform.LINUX,
            ft.PagePlatform.MACOS,
        ):
            page.window.width = AppConfig.DEFAULT_SCREEN["width"]
            page.window.height = AppConfig.DEFAULT_SCREEN["height"]

        from core.i18n import I18n

        I18n.load("pt")

        from core.router import Router
        from core.session import SessionManager

        router = Router.get(page)
        public_routes = ["/forgot-password", "/reset-password", "/register", "/invite"]

        # JD-B-001: record form state when a view is rendered, so a WebSocket
        # reconnect can tell user input from a freshly built view. The wrappers
        # live on this session's router, not on the shared route table.
        input_baseline = ViewInputBaseline()
        router.routes = {
            _route_path: input_baseline.track(_route_renderer)
            for _route_path, _route_renderer in router.routes.items()
        }

        def on_resize(e: object) -> None:
            width = getattr(page, "width", None) or 1280
            new_device = get_device_type(width)
            if new_device != AppState.device:
                AppState.device = new_device
                current_active_route = router.current_route
                if SessionManager.is_logged_in(page):
                    # Jamás redirigir al login o rutas públicas si está autenticado
                    if (
                        current_active_route in public_routes
                        or current_active_route == "/login"
                    ):
                        current_active_route = "/"
                router.navigate(current_active_route)

        def _extract_voice_session(route_str: str) -> str | None:
            """Extract voice_session parameter from route, page.query or page.url."""
            if "?" in route_str:
                from urllib.parse import parse_qs, urlparse

                params = parse_qs(urlparse(route_str).query)
                if "voice_session" in params:
                    return params["voice_session"][0]

            if hasattr(page, "query") and page.query:
                try:
                    val = page.query.get("voice_session")
                    if val:
                        return val
                except Exception:
                    pass

            page_url = getattr(page, "url", "")
            if page_url and "?" in page_url:
                from urllib.parse import parse_qs, urlparse

                params = parse_qs(urlparse(page_url).query)
                if "voice_session" in params:
                    return params["voice_session"][0]

            return None

        def _navigate_to_route(route: str) -> None:
            """Route navigation respecting auth state and public routes.
            Strips query params before matching (token read from page.query).
            """
            clean_route = route.split("?")[0]

            # Si la sesión en memoria no está activa, restaurarla
            # si el usuario regresa del flujo de dictado por voz
            if not SessionManager.is_logged_in(page):
                voice_sess = _extract_voice_session(route)
                if voice_sess:
                    SessionManager.restore_voice_session(page, voice_sess)

            if SessionManager.is_logged_in(page):
                if clean_route in (
                    "/login",
                    "/register",
                    "/forgot-password",
                    "/reset-password",
                ):
                    # Authenticated users should never see login/auth screens
                    router.navigate("/")
                else:
                    # Authenticated user: navigate to requested route
                    # (e.g. /expenses, /history, /invite, /)
                    router.navigate(route)
            elif clean_route in public_routes:
                # Public routes (forgot-password, reset-password, register, invite)
                # No auth required — navigate directly, preserving query params
                router.navigate(route)
            else:
                # No session — go to login
                router.navigate("/login")

        def on_route_change(e: ft.RouteChangeEvent) -> None:
            """Handle URL route changes from browser navigation."""
            _navigate_to_route(e.route)

        lifecycle = SessionReconnectController()

        def on_disconnect(e: ft.ControlEvent | None = None) -> None:
            """Pause session heartbeat while WebSocket transport is disconnected."""
            lifecycle.handle_disconnect()
            logger.debug("[MAIN] Client WebSocket disconnected")

        def on_connect(e: ft.ControlEvent | None = None) -> None:
            """Handle client connection/reconnection and resync current view."""
            if not lifecycle.should_resync_on_connect():
                logger.debug("[MAIN] Startup in progress; skipping initial on_connect")
                return

            logger.info(
                "[MAIN] Page connected/reconnected: route=%s",
                getattr(page, "route", None),
            )
            current_route = getattr(page, "route", "") or ""
            voice_sess = _extract_voice_session(current_route)
            if not voice_sess and hasattr(page, "query") and page.query:
                with contextlib.suppress(Exception):
                    voice_sess = page.query.get("voice_session")

            if voice_sess:
                logger.info("[MAIN] Voice session detected on connect: %s", voice_sess)
                if not SessionManager.is_logged_in(page):
                    SessionManager.restore_voice_session(page, voice_sess)

                expenses_view = (
                    page.data.get("expenses_view")
                    if hasattr(page, "data") and isinstance(page.data, dict)
                    else None
                )
                if expenses_view and hasattr(expenses_view, "voice_handler"):
                    logger.info(
                        "[MAIN] Triggering voice recovery on reconnect for session %s",
                        voice_sess,
                    )
                    expenses_view.voice_handler.start_pending_recovery(voice_sess)
                else:
                    _navigate_to_route(current_route or "/expenses")
            else:
                target_route = resolve_reconnect_target(
                    router.current_route,
                    current_route,
                    input_baseline.has_unsaved_input(page.controls),
                )
                if target_route is None:
                    logger.info(
                        "[MAIN] Pending or unknown input on route=%s; "
                        "keeping the live view",
                        current_route,
                    )
                    _notify_reconnect_preserved(page)
                    return
                logger.info(
                    "[MAIN] Resyncing route on WebSocket reconnect: %s",
                    target_route,
                )
                _navigate_to_route(target_route)

        page.on_resize = on_resize
        page.on_route_change = on_route_change
        page.on_connect = on_connect
        page.on_disconnect = on_disconnect
        AppState.device = get_device_type(page.width or 1280)

        heartbeat_control = ft.Container(
            width=0,
            height=0,
            visible=False,
            tooltip="hb-0",
        )
        if hasattr(page, "overlay") and isinstance(page.overlay, list):
            page.overlay.append(heartbeat_control)

        # Navigate to the current URL (handles deep links correctly)
        # page.go triggers on_route_change which calls _navigate_to_route
        initial_route = page.route or "/login"
        _navigate_to_route(initial_route)
        lifecycle.mark_ready()

        logger.info("Aplicação iniciada com sucesso")

        async def _keepalive() -> None:
            while True:
                try:
                    await asyncio.sleep(25)
                    lifecycle.send_heartbeat(heartbeat_control)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.debug("[MAIN] Keepalive heartbeat skipped: %s", exc)

        if os.getenv("POSTGRES_HOST"):
            page.run_task(_keepalive)

    except Exception as e:
        GlobalErrorHandler.handle(page, e)


# Detectar si estamos en Docker (modo web) o local (modo desktop)
# Si existe POSTGRES_HOST, estamos en Docker
_assets_dir = str((Path(__file__).parent / "assets").resolve())
if os.getenv("POSTGRES_HOST"):
    ft.run(
        main,
        assets_dir=_assets_dir,
        view=ft.AppView.WEB_BROWSER,
        port=int(os.getenv("APP_PORT", "8550")),
        host="0.0.0.0",
        web_renderer=ft.WebRenderer.CANVAS_KIT,
    )
else:
    # Modo desktop para desarrollo local
    ft.run(main, assets_dir=_assets_dir)

"""
Pruebas de persistencia del Modo Campo y estabilidad de Router/on_resize.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from core.responsive import get_device_type
from core.router import Router
from core.session import SessionManager, _sessions
from core.state import AppState
from models.user_model import User
from repositories.family_repository import FamilyRepository


class MockSession:
    def __init__(self, session_id: str = "test-session-persistence"):
        self.id = session_id


class MockPage:
    def __init__(self, session_id: str = "test-session-persistence"):
        self.session = MockSession(session_id)
        self.data: dict = {}
        self.controls: list = []
        self.width = 1200
        self.route = "/"

    def add(self, control):
        self.controls.append(control)

    def update(self):
        pass


@pytest.fixture(autouse=True)
def clean_sessions():
    _sessions.clear()
    yield
    _sessions.clear()


class TestFamilyRepositoryCampo:
    def test_get_and_set_campo_enabled(self, db_session):
        # Crear familia de prueba
        db_session.execute(
            text(
                "INSERT INTO familias (id, nombre, email, activo, campo_enabled) "
                "VALUES (9999, 'Familia Campo Test', 'campo@test.com', TRUE, FALSE)"
            )
        )
        db_session.commit()

        repo = FamilyRepository(session=db_session)

        # Inicialmente debe ser False
        assert repo.get_campo_enabled(9999) is False

        # Activar modo campo
        res = repo.set_campo_enabled(9999, True)
        assert res.is_ok()
        assert repo.get_campo_enabled(9999) is True

        # Desactivar modo campo
        res = repo.set_campo_enabled(9999, False)
        assert res.is_ok()
        assert repo.get_campo_enabled(9999) is False

    def test_get_campo_enabled_nonexistent_family(self, db_session):
        repo = FamilyRepository(session=db_session)
        assert repo.get_campo_enabled(999999) is False


class TestSessionManagerCampoIntegration:
    def test_login_loads_campo_enabled_from_family(self, db_session, monkeypatch):
        # Crear familia con campo_enabled = True
        db_session.execute(
            text(
                "INSERT INTO familias (id, nombre, email, activo, campo_enabled) "
                "VALUES (8888, 'Familia Agro', 'agro@test.com', TRUE, TRUE)"
            )
        )
        db_session.commit()

        # Mock FamilyRepository inside session to use db_session
        repo = FamilyRepository(session=db_session)
        monkeypatch.setattr(
            "repositories.family_repository.FamilyRepository", lambda: repo
        )

        page = MockPage()
        user = User(
            id=1,
            familia_id=8888,
            username="hernan_agro",
            password_hash="fakehash",
        )

        # Antes del login
        assert not SessionManager.is_campo_enabled(page)

        # Login
        SessionManager.login(page, user)

        # Debe estar autenticado y con modo campo activo
        assert SessionManager.is_logged_in(page)
        assert SessionManager.is_campo_enabled(page) is True


class TestRouterSingletonAndSync:
    def test_router_get_returns_same_instance(self):
        page = MockPage()
        router1 = Router.get(page)
        router2 = Router.get(page)

        assert router1 is router2
        assert page.data["router"] is router1

    def test_router_current_route_synced_with_page_data(self):
        page = MockPage()
        router = Router.get(page)

        assert router.current_route == "/"
        assert page.data["current_route"] == "/"

        router.current_route = "/expenses"
        assert router.current_route == "/expenses"
        assert page.data["current_route"] == "/expenses"


class TestResizeAntiLogout:
    def test_resize_never_redirects_authenticated_user_to_login(self):
        page = MockPage()
        router = Router.get(page)

        # Simular usuario logueado en /expenses
        user = User(
            id=1,
            familia_id=1,
            username="productor",
            password_hash="fakehash",
        )
        SessionManager.login(page, user)
        router.current_route = "/expenses"
        AppState.device = "desktop"

        # Redimensionar a mobile
        new_device = get_device_type(400)
        assert new_device == "mobile"
        assert new_device != AppState.device

        # Lógica de on_resize tal como está implementada en main.py
        public_routes = ["/forgot-password", "/reset-password", "/register", "/invite"]
        current_active_route = router.current_route
        if SessionManager.is_logged_in(page):
            if (
                current_active_route in public_routes
                or current_active_route == "/login"
            ):
                current_active_route = "/"

        # La ruta NO debe ser /login, debe permanecer en /expenses
        assert current_active_route == "/expenses"
        assert current_active_route != "/login"

    def test_resize_redirects_to_dashboard_if_active_was_login_while_authenticated(
        self,
    ):
        page = MockPage()
        router = Router.get(page)

        user = User(
            id=1,
            familia_id=1,
            username="productor",
            password_hash="fakehash",
        )
        SessionManager.login(page, user)
        # Por algún motivo la ruta quedó en /login (huérfana)
        router.current_route = "/login"

        public_routes = ["/forgot-password", "/reset-password", "/register", "/invite"]
        current_active_route = router.current_route
        if SessionManager.is_logged_in(page):
            if (
                current_active_route in public_routes
                or current_active_route == "/login"
            ):
                current_active_route = "/"

        # Debe rescatarlo y llevarlo a "/" en lugar de /login
        assert current_active_route == "/"


class TestTopBarCampoShortcut:
    @staticmethod
    def _build_top_bar(campo_enabled: bool):
        import flet as ft

        from views.layouts.main_layout import MainLayout

        page = MockPage()
        user = User(
            id=1,
            familia_id=1,
            username="admin",
            password_hash="fakehash",
        )
        SessionManager.login(page, user)
        SessionManager.set_campo_enabled(page, campo_enabled)

        navigated: list[str] = []
        router = type(
            "StubRouter",
            (),
            {"current_route": "/", "navigate": lambda _self, p: navigated.append(p)},
        )()

        layout = MainLayout.__new__(MainLayout)
        layout._page = page
        layout._router = router
        layout._on_whatsapp_click = lambda _: None
        layout._on_logout = lambda _: None

        app_bar = layout._top_bar()
        assert isinstance(app_bar, ft.AppBar)
        return app_bar, navigated

    def test_top_bar_shows_campo_pill_and_menu_label_when_campo_disabled(self):
        import flet as ft

        app_bar, navigated = self._build_top_bar(campo_enabled=False)
        assert isinstance(app_bar.title, ft.Row)

        campo_pill = next(
            ctrl
            for ctrl in app_bar.title.controls
            if isinstance(ctrl, ft.Container)
            and isinstance(ctrl.content, ft.Text)
            and ctrl.content.value == "🐄 Campo"
        )
        assert callable(campo_pill.on_click)
        campo_pill.on_click(None)
        assert navigated == ["/settings"]

        whatsapp_btn = app_bar.actions[0]
        assert isinstance(whatsapp_btn, ft.Container)
        assert callable(whatsapp_btn.on_click)
        assert isinstance(whatsapp_btn.content, ft.Row)
        assert any(
            isinstance(ctrl, ft.Image) and ctrl.src == "/icons/whatsapp.png"
            for ctrl in whatsapp_btn.content.controls
        )
        assert any(
            isinstance(ctrl, ft.Text) and ctrl.value == "WhatsApp"
            for ctrl in whatsapp_btn.content.controls
        )

        user_idx = next(
            idx
            for idx, action in enumerate(app_bar.actions)
            if isinstance(action, ft.Text) and action.value == "👤 admin"
        )
        assert isinstance(app_bar.actions[user_idx + 1], ft.PopupMenuButton)

        menu_btn = app_bar.actions[user_idx + 1]
        menu_texts = [
            ctrl.value
            for item in menu_btn.items
            if hasattr(item, "content") and item.content is not None
            for ctrl in getattr(item.content, "controls", [])
            if isinstance(ctrl, ft.Text)
        ]
        assert "Configuración y Campo" in menu_texts

    def test_top_bar_shows_switcher_and_settings_icon_when_campo_enabled(self):
        import flet as ft

        from views.components.entorno_switcher import EntornoSwitcher

        app_bar, navigated = self._build_top_bar(campo_enabled=True)
        assert isinstance(app_bar.title, ft.Row)

        assert any(
            isinstance(ctrl, EntornoSwitcher) and ctrl.visible
            for ctrl in app_bar.title.controls
        )
        assert not any(
            isinstance(ctrl, ft.Container)
            and isinstance(ctrl.content, ft.Text)
            and ctrl.content.value == "🐄 Campo"
            for ctrl in app_bar.title.controls
        )

        settings_btn = next(
            ctrl
            for ctrl in app_bar.title.controls
            if isinstance(ctrl, ft.IconButton)
            and ctrl.icon == ft.Icons.SETTINGS_OUTLINED
        )
        assert callable(settings_btn.on_click)
        settings_btn.on_click(None)
        assert navigated == ["/settings"]

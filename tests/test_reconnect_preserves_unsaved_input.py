"""JD-B-001 / spec S1: a WebSocket reconnect must never destroy unsaved input.

Flet fires `page.on_connect` when the client re-connects (screen lock/unlock, a
transient WebSocket drop, network toggling). `Router.navigate()` clears the page
and builds a brand new view, so resyncing unconditionally wipes a half-filled
form (e.g. /expenses) with no user message.

Contract under test (core/session_lifecycle.py):

- `resolve_reconnect_target(current_route, page_route, has_unsaved_changes)`
  returns the route to resync, or `None` to keep the live view untouched.
- `ViewInputBaseline` records the user-editable control values right after a
  view render (main.py decorates the router renderers with `track`), so a later
  reconnect can tell user input from a freshly built view.
- A control that appears *after* the render (the ticket OCR form is only built
  when the scan result arrives) has no baseline, so its state is unknown: while
  it holds data the reconnect must stay conservative and keep the live view.
"""

from __future__ import annotations

from typing import Any

import flet as ft
import pytest

from core.session_lifecycle import ViewInputBaseline, resolve_reconnect_target


class TicketConfirmForm:
    """Replica of views/pages/ticket_upload_view.py's OCR confirm form.

    `render()` only produces the IDLE state. The editable CONFIRM fields are
    created later, inside `_renderizar()`, once the OCR result arrives — after
    the router already captured its baseline. Their values come from the OCR
    result, so the server cannot tell them apart from user edits.
    """

    def __init__(self) -> None:
        self.body = ft.Column(controls=[ft.Text("Subí una foto del ticket")])
        self.monto: ft.TextField | None = None
        self.descripcion: ft.TextField | None = None
        self.fecha: ft.TextField | None = None

    def render(self) -> ft.Control:
        # MainLayout keeps the body by reference, so the live tree is walkable.
        return ft.Column(controls=[self.body])

    def show_ocr_result(self, monto: str = "1450.50") -> None:
        """Mirror `_renderizar()` switching to `_Estado.CONFIRM`."""
        self.monto = ft.TextField(label="Monto ($)", value=monto)
        self.descripcion = ft.TextField(label="Descripción", value="Devoto")
        self.fecha = ft.TextField(label="Fecha", value="2024-05-01")
        self.body.controls.clear()
        self.body.controls.append(
            ft.Column(controls=[self.monto, self.descripcion, self.fecha])
        )

    def clear_fields(self) -> None:
        for field in (self.monto, self.descripcion, self.fecha):
            assert field is not None
            field.value = ""


class ExpenseForm:
    """Minimal replica of the /expenses form tree: nested, with a hidden subform."""

    def __init__(self) -> None:
        self.descripcion = ft.TextField(label="Descripción")
        self.monto = ft.TextField(label="Monto ($)", value="")
        self.currency = ft.Dropdown(
            label="Moneda",
            value="UYU",
            options=[
                ft.dropdown.Option("UYU"),
                ft.dropdown.Option("USD"),
            ],
        )
        self.compartir = ft.Switch(label="Compartir gasto con el hogar", value=False)
        self.cuotas = ft.TextField(label="Cuotas", value="", visible=False)
        self.total = ft.Text(value="$0.00")
        self.root = ft.Column(
            controls=[
                ft.Text(value="Registrar gasto"),
                ft.Container(
                    content=ft.Row(controls=[self.descripcion, self.monto]),
                ),
                ft.ResponsiveRow(
                    controls=[ft.Container(content=self.currency)],
                ),
                ft.Container(content=self.compartir),
                ft.Container(
                    content=ft.Column(controls=[self.cuotas]),
                    visible=False,
                ),
                ft.Container(content=self.total),
            ]
        )


@pytest.fixture
def form() -> ExpenseForm:
    return ExpenseForm()


def _render_tracked(baseline: ViewInputBaseline, root: ft.Control) -> ft.Control:
    """Mirror main.py: every router renderer is decorated with `baseline.track`."""
    routes = {"/expenses": baseline.track(lambda _page, _router: root)}
    return routes["/expenses"](None, None)


def _track_and_render(
    baseline: ViewInputBaseline, route: str, render: Any
) -> ft.Control:
    """Render a route through the tracker, exactly like main.py does."""
    routes = {route: baseline.track(lambda _page, _router: render())}
    return routes[route](None, None)


def test_reconnect_is_skipped_when_the_view_has_unsaved_changes() -> None:
    assert resolve_reconnect_target("/expenses", "/expenses", True) is None


@pytest.mark.parametrize(
    ("current_route", "page_route", "expected"),
    [
        ("/expenses", "/expenses", "/expenses"),
        ("/noticias", "/", "/noticias"),
        ("", "/settings", "/settings"),
        (None, None, "/"),
    ],
)
def test_reconnect_resync_stays_when_nothing_is_pending(
    current_route: str | None,
    page_route: str | None,
    expected: str,
) -> None:
    assert resolve_reconnect_target(current_route, page_route, False) == expected


def test_typed_text_after_render_is_reported_as_unsaved(form: ExpenseForm) -> None:
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    assert baseline.has_unsaved_input([rendered]) is False

    form.descripcion.value = "Supermercado Devoto"
    form.monto.value = "1450"

    assert baseline.has_unsaved_input([rendered]) is True
    assert resolve_reconnect_target("/expenses", "/expenses", True) is None


def test_untouched_form_keeps_the_existing_resync(form: ExpenseForm) -> None:
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    has_unsaved = baseline.has_unsaved_input([rendered])

    assert has_unsaved is False
    assert (
        resolve_reconnect_target("/expenses", "/expenses", has_unsaved) == "/expenses"
    )


def test_clearing_a_prefilled_field_does_not_block_the_resync(
    form: ExpenseForm,
) -> None:
    """An emptied field holds no data to lose, so the resync stays enabled."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.currency.value = None

    assert baseline.has_unsaved_input([rendered]) is False


@pytest.mark.parametrize(("before", "after"), [(False, True), (True, False)])
def test_toggled_switch_counts_as_unsaved(
    form: ExpenseForm, before: bool, after: bool
) -> None:
    form.compartir.value = before
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.compartir.value = after

    assert baseline.has_unsaved_input([rendered]) is True


def test_hidden_subform_fields_are_tracked(form: ExpenseForm) -> None:
    """The installment panel is hidden until "tarjeta de crédito" is selected."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.cuotas.value = "6"

    assert baseline.has_unsaved_input([rendered]) is True


def test_changes_in_non_editable_text_are_ignored(form: ExpenseForm) -> None:
    """A rendered label (no user input) must not be mistaken for typed data."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.total.value = "$9.999.999"

    assert baseline.has_unsaved_input([rendered]) is False


def test_inputs_created_after_the_render_are_treated_as_unknown(
    form: ExpenseForm,
) -> None:
    """No baseline means unknown, so a control holding data blocks the resync."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.root.controls.append(ft.TextField(label="Notas", value="texto nuevo"))

    assert baseline.has_unsaved_input([rendered]) is True


def test_inputs_created_after_the_render_while_blank_keep_the_resync(
    form: ExpenseForm,
) -> None:
    """A late, still-empty control holds nothing a resync could destroy."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    notas = ft.TextField(label="Notas", value="")
    form.root.controls.append(notas)
    assert baseline.has_unsaved_input([rendered]) is False

    notas.value = "texto nuevo"
    assert baseline.has_unsaved_input([rendered]) is True


def test_ticket_confirm_form_blocks_the_reconnect_resync() -> None:
    """JD-B-001: the OCR confirm fields only exist after the initial render.

    On a phone screen lock/unlock the reconnect must keep that view: resyncing
    rebuilds TicketUploadView and silently drops the reviewed OCR values.
    """
    view = TicketConfirmForm()
    baseline = ViewInputBaseline()
    rendered = _track_and_render(baseline, "/ticket-upload", view.render)

    view.show_ocr_result()

    assert baseline.has_unsaved_input([rendered]) is True
    assert resolve_reconnect_target("/ticket-upload", "/ticket-upload", True) is None


def test_late_confirm_form_stays_guarded_on_repeated_reconnects() -> None:
    """A second reconnect must not mistake the guarded form for a clean one."""
    view = TicketConfirmForm()
    baseline = ViewInputBaseline()
    rendered = _track_and_render(baseline, "/ticket-upload", view.render)
    view.show_ocr_result()

    first = baseline.has_unsaved_input([rendered])
    second = baseline.has_unsaved_input([rendered])

    assert first is True
    assert second is True


def test_emptied_late_confirm_form_allows_the_resync() -> None:
    """Once the user empties those fields there is no data left to protect."""
    view = TicketConfirmForm()
    baseline = ViewInputBaseline()
    rendered = _track_and_render(baseline, "/ticket-upload", view.render)
    view.show_ocr_result()
    assert baseline.has_unsaved_input([rendered]) is True

    view.clear_fields()

    assert baseline.has_unsaved_input([rendered]) is False
    assert (
        resolve_reconnect_target("/ticket-upload", "/ticket-upload", False)
        == "/ticket-upload"
    )


def test_each_render_refreshes_the_baseline(form: ExpenseForm) -> None:
    """Re-rendering a view (navigation) starts a new, clean baseline."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)
    form.descripcion.value = "Media carga"
    assert baseline.has_unsaved_input([rendered]) is True

    fresh = ExpenseForm()
    re_rendered = _render_tracked(baseline, fresh.root)

    # The view built by the new render is clean, so ordinary navigation keeps
    # resyncing. (The stale tree is no longer what the page shows.)
    assert baseline.has_unsaved_input([re_rendered]) is False
    assert resolve_reconnect_target("/expenses", "/expenses", False) == "/expenses"

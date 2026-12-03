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
"""

from __future__ import annotations

import flet as ft
import pytest

from core.session_lifecycle import ViewInputBaseline, resolve_reconnect_target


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


def test_inputs_created_after_the_render_are_not_counted(form: ExpenseForm) -> None:
    """Bounded contract: only controls present at render time can be compared."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)

    form.root.controls.append(ft.TextField(label="Notas", value="texto nuevo"))

    assert baseline.has_unsaved_input([rendered]) is False


def test_each_render_refreshes_the_baseline(form: ExpenseForm) -> None:
    """Re-rendering a view (navigation) starts a new, clean baseline."""
    baseline = ViewInputBaseline()
    rendered = _render_tracked(baseline, form.root)
    form.descripcion.value = "Media carga"

    fresh = ExpenseForm()
    re_rendered = _render_tracked(baseline, fresh.root)

    assert baseline.has_unsaved_input([rendered]) is False
    assert baseline.has_unsaved_input([re_rendered]) is False

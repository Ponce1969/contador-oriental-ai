"""Unit tests for WebSocket reconnect recovery, heartbeat, and singleton tasks."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.session_lifecycle import ProcessBackgroundManager, SessionReconnectController


@pytest.mark.asyncio
async def test_process_background_manager_starts_initializers_and_tasks_only_once() -> (
    None
):
    manager = ProcessBackgroundManager()
    sync_calls: list[str] = []
    async_calls: list[str] = []

    async def _sample_task() -> None:
        async_calls.append("ran")

    first = manager.start_once(
        sync_initializers=[lambda: sync_calls.append("db_init")],
        async_tasks=[_sample_task],
        schedule_fn=lambda fn: asyncio.create_task(fn()),
    )
    second = manager.start_once(
        sync_initializers=[lambda: sync_calls.append("db_init_again")],
        async_tasks=[_sample_task],
        schedule_fn=lambda fn: asyncio.create_task(fn()),
    )
    await asyncio.sleep(0)

    assert first is True
    assert second is False
    assert manager.started is True
    assert sync_calls == ["db_init"]
    assert async_calls == ["ran"]


def test_reconnect_controller_blocks_initial_connect_then_resyncs_after_ready() -> None:
    controller = SessionReconnectController()

    assert controller.should_resync_on_connect() is False

    controller.mark_ready()
    controller.handle_disconnect()
    assert controller.connected is False

    assert controller.should_resync_on_connect() is True
    assert controller.connected is True


@pytest.mark.parametrize(
    ("router_route", "page_route", "expected"),
    [
        ("/noticias", "/", "/noticias"),
        ("/expenses", "/login", "/expenses"),
        ("", "/settings", "/settings"),
        (None, "", "/"),
        (None, None, "/"),
    ],
)
def test_resolve_reconnect_route_preserves_active_router_route(
    router_route: str | None,
    page_route: str | None,
    expected: str,
) -> None:
    assert (
        SessionReconnectController.resolve_reconnect_route(router_route, page_route)
        == expected
    )


def test_send_heartbeat_mutates_control_only_while_connected_and_swallows_errors() -> (
    None
):
    controller = SessionReconnectController()
    updates: list[str] = []
    control = SimpleNamespace(
        tooltip="hb-0",
        update=lambda: updates.append("updated"),
    )

    assert controller.send_heartbeat(control) is True
    assert control.tooltip == "hb-1"
    assert updates == ["updated"]

    controller.handle_disconnect()
    assert controller.send_heartbeat(control) is False
    assert control.tooltip == "hb-1"
    assert updates == ["updated"]

    controller.mark_ready()
    assert controller.should_resync_on_connect() is True
    assert controller.send_heartbeat(control) is True
    assert control.tooltip == "hb-2"
    assert updates == ["updated", "updated"]

    def _raise_runtime() -> None:
        raise RuntimeError("detached")

    broken_control = SimpleNamespace(tooltip="hb-0", update=_raise_runtime)
    assert controller.send_heartbeat(broken_control) is False
    assert controller.send_heartbeat(None) is False

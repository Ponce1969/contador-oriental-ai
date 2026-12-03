"""Session reconnect, WebSocket heartbeat, and singleton background task helpers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from threading import Lock
from typing import Any


class ProcessBackgroundManager:
    """Ensures process-wide initializers and schedulers run only once per process."""

    def __init__(self) -> None:
        self._started: bool = False
        self._lock = Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def started(self) -> bool:
        """Return whether process-wide background services have been started."""
        with self._lock:
            return self._started

    def start_once(
        self,
        sync_initializers: list[Callable[[], None]],
        async_tasks: list[Callable[[], Coroutine[Any, Any, None]]],
        schedule_fn: Callable[[Callable[..., Any]], Any] | None = None,
    ) -> bool:
        """Start sync initializers and background coroutines once per process."""
        with self._lock:
            if self._started:
                return False
            self._started = True

        for init_fn in sync_initializers:
            init_fn()

        for task_factory in async_tasks:
            if schedule_fn is not None:
                task = schedule_fn(task_factory)
            else:
                task = asyncio.create_task(task_factory())
            if isinstance(task, asyncio.Task):
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

        return True

    def reset_for_tests(self) -> None:
        """Reset started state for isolated unit tests."""
        with self._lock:
            self._started = False
            self._tasks.clear()


process_background_manager = ProcessBackgroundManager()


class SessionReconnectController:
    """Tracks WebSocket readiness, reconnect route recovery, and active heartbeats."""

    def __init__(self) -> None:
        self.ready: bool = False
        self.connected: bool = True
        self.heartbeat_tick: int = 0

    def mark_ready(self) -> None:
        """Mark initial page navigation complete so reconnect events may resync."""
        self.ready = True

    def handle_disconnect(self) -> None:
        """Pause heartbeat emission while the client WebSocket is disconnected."""
        self.connected = False

    @staticmethod
    def resolve_reconnect_route(
        router_current_route: str | None,
        page_route: str | None,
    ) -> str:
        """Pick the real in-app route to restore after a WebSocket reconnect."""
        if router_current_route and router_current_route.strip():
            return router_current_route
        if page_route and page_route.strip():
            return page_route
        return "/"

    def should_resync_on_connect(self) -> bool:
        """Return True when reconnect occurs after initial startup completed."""
        if not self.ready:
            return False
        self.connected = True
        return True

    def send_heartbeat(self, heartbeat_control: Any) -> bool:
        """Mutate and push an invisible control diff to keep proxy tunnels active."""
        if not self.connected or heartbeat_control is None:
            return False

        self.heartbeat_tick += 1
        heartbeat_control.tooltip = f"hb-{self.heartbeat_tick}"
        try:
            heartbeat_control.update()
        except (RuntimeError, AttributeError):
            return False
        return True

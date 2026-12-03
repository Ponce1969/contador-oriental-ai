"""Session reconnect, WebSocket heartbeat, and singleton background task helpers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine, Iterator
from functools import wraps
from threading import Lock
from typing import Any

import flet as ft

logger = logging.getLogger(__name__)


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

            try:
                for init_fn in sync_initializers:
                    init_fn()
            except Exception:
                logger.exception(
                    "Process background initialization failed; it will be retried"
                )
                raise

            # Keep the lock across initialization and scheduling so concurrent
            # sessions cannot both start the process-wide services.
            self._started = True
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


_INPUT_EVENT_ATTRIBUTES = ("on_change", "on_select", "on_text_change")


def is_user_input_control(control: Any) -> bool:
    """Return True for controls that hold user-editable input.

    Read-only value carriers (``ft.Text``, ``ft.ProgressBar``) are excluded: they
    expose ``value`` but no editing event, so a change there is never user input.
    """
    if not isinstance(control, ft.Control) or not hasattr(control, "value"):
        return False
    return any(hasattr(control, attr) for attr in _INPUT_EVENT_ATTRIBUTES)


def _iter_nested_controls(value: Any, seen: set[int]) -> Iterator[ft.Control]:
    """Yield every control of a view tree, walking containers and collections."""
    if isinstance(value, ft.Control):
        candidates: Any = [value]
    elif isinstance(value, (list, tuple, set)):
        candidates = value
    elif isinstance(value, dict):
        candidates = value.values()
    else:
        return

    for control in candidates:
        if not isinstance(control, ft.Control) or id(control) in seen:
            continue
        seen.add(id(control))
        yield control
        for name, attribute in vars(control).items():
            # Private attributes hold Flet internals (page/session back-references).
            if name.startswith("_"):
                continue
            yield from _iter_nested_controls(attribute, seen)


def _is_blank(value: Any) -> bool:
    """Return True for empty values, which hold no data a resync could destroy."""
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def collect_input_values(controls: Any) -> dict[int, Any]:
    """Snapshot the value of every user-editable control of a rendered view."""
    return {
        id(control): getattr(control, "value", None)
        for control in _iter_nested_controls(controls, set())
        if is_user_input_control(control)
    }


class ViewInputBaseline:
    """Remembers the input values captured when the current view was rendered.

    Views may create editable controls *after* their render: the ticket OCR
    form only exists once the scan result arrives and the state switches to
    CONFIRM. Such a control was never compared against a clean baseline, so the
    server cannot tell retroactively whether the app prefilled it or the user
    typed into it. It is therefore treated as "unknown" and reported as
    unsaved while it holds data — a reconnect must keep the live view rather
    than rebuild it and silently drop whatever is inside.
    """

    def __init__(self) -> None:
        self._clean: dict[int, Any] = {}
        self._unknown: set[int] = set()

    def capture(self, controls: Any) -> None:
        """Record the current input values as the clean, just-rendered state."""
        self._clean = collect_input_values(controls)
        self._unknown.clear()

    def has_unsaved_input(self, controls: Any) -> bool:
        """Return True when the live view holds input the user could lose."""
        unsaved = False
        for control in _iter_nested_controls(controls, set()):
            if not is_user_input_control(control):
                continue
            control_id = id(control)
            value = getattr(control, "value", None)

            if control_id in self._unknown:
                if _is_blank(value):
                    # Emptied by the user: nothing left to protect.
                    self._unknown.discard(control_id)
                    self._clean[control_id] = value
                    continue
                unsaved = True
                continue

            if control_id not in self._clean:
                # First observation after the render. Record it so later
                # observations compare normally instead of guessing again.
                self._clean[control_id] = value
                if not _is_blank(value):
                    self._unknown.add(control_id)
                    unsaved = True
                continue

            if _is_blank(value):
                continue
            if value != self._clean[control_id]:
                unsaved = True
        return unsaved

    def track(self, render_view: Callable[..., Any]) -> Callable[..., Any]:
        """Decorate a router renderer so every rendered view seeds a baseline."""

        @wraps(render_view)
        def _tracked_render_view(*args: Any, **kwargs: Any) -> Any:
            control = render_view(*args, **kwargs)
            self.capture(control)
            return control

        return _tracked_render_view

    def reset(self) -> None:
        """Forget the recorded baseline."""
        self._clean.clear()
        self._unknown.clear()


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


def resolve_reconnect_target(
    current_route: str | None,
    page_route: str | None,
    has_unsaved_changes: bool,
) -> str | None:
    """Pick the route to resync after a reconnect, or None to keep the live view.

    A reconnect (screen lock/unlock, transient WebSocket drop) is not a deliberate
    navigation, so it must never discard typed-but-unsaved input: the caller keeps
    the current view and only reports the reconnect to the user.
    """
    if has_unsaved_changes:
        return None
    return SessionReconnectController.resolve_reconnect_route(current_route, page_route)

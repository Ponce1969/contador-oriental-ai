"""Retry behavior for process-wide startup initialization."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any

import pytest

from core.session_lifecycle import ProcessBackgroundManager


async def _sample_task() -> None:
    return None


def test_failed_initializer_is_retried_and_schedulers_start_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = ProcessBackgroundManager()
    initializer_calls = 0
    scheduled: list[Callable[[], Coroutine[Any, Any, None]]] = []

    def initialize() -> None:
        nonlocal initializer_calls
        initializer_calls += 1
        if initializer_calls == 1:
            raise RuntimeError("database temporarily unavailable")

    def start() -> bool:
        return manager.start_once(
            sync_initializers=[initialize],
            async_tasks=[_sample_task],
            schedule_fn=lambda task_factory: scheduled.append(task_factory),
        )

    caplog.set_level(logging.ERROR, logger="core.session_lifecycle")
    with pytest.raises(RuntimeError, match="database temporarily unavailable"):
        start()
    scheduled_after_failure = len(scheduled)

    retry_result = start()

    assert retry_result is True, (
        f"retry returned {retry_result}; initializer calls={initializer_calls}"
    )
    assert initializer_calls == 2
    assert scheduled_after_failure == 0
    assert scheduled == [_sample_task]
    assert manager.started is True
    assert "database temporarily unavailable" in caplog.text
    assert start() is False
    assert initializer_calls == 2
    assert scheduled == [_sample_task]


def test_concurrent_start_once_calls_are_single_flight() -> None:
    manager = ProcessBackgroundManager()
    initializer_entered = Event()
    second_call_entered = Event()
    release_initializer = Event()
    initializer_calls = 0
    scheduled: list[Callable[[], Coroutine[Any, Any, None]]] = []

    def initialize() -> None:
        nonlocal initializer_calls
        initializer_calls += 1
        initializer_entered.set()
        if not release_initializer.wait(timeout=5):
            raise TimeoutError("initializer was not released")

    def start(is_second_call: bool = False) -> bool:
        if is_second_call:
            second_call_entered.set()
        return manager.start_once(
            sync_initializers=[initialize],
            async_tasks=[_sample_task],
            schedule_fn=lambda task_factory: scheduled.append(task_factory),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(start)
        assert initializer_entered.wait(timeout=2)
        second = executor.submit(start, True)
        assert second_call_entered.wait(timeout=2)
        release_initializer.set()
        results = [first.result(timeout=2), second.result(timeout=2)]

    assert sorted(results) == [False, True]
    assert initializer_calls == 1
    assert scheduled == [_sample_task]
    assert manager.started is True

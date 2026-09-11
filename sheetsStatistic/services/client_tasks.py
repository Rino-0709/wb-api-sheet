"""Track and cancel background tasks that belong to one client."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator


_ACTIVE_TASKS: dict[int, dict[asyncio.Task, int]] = defaultdict(dict)


@asynccontextmanager
async def track_client_task(cabinet_id: int) -> AsyncIterator[None]:
    """Register the current task, supporting nested tracked calls."""
    task = asyncio.current_task()
    if task is None:
        yield
        return

    tasks = _ACTIVE_TASKS[cabinet_id]
    tasks[task] = tasks.get(task, 0) + 1
    try:
        yield
    finally:
        remaining = tasks.get(task, 1) - 1
        if remaining > 0:
            tasks[task] = remaining
        else:
            tasks.pop(task, None)
        if not tasks:
            _ACTIVE_TASKS.pop(cabinet_id, None)


async def cancel_client_tasks(cabinet_id: int) -> int:
    """Cancel all currently tracked tasks for a client."""
    current = asyncio.current_task()
    tasks = [
        task
        for task in _ACTIVE_TASKS.get(cabinet_id, {})
        if task is not current and not task.done()
    ]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return len(tasks)


_PAUSED_CLIENTS: dict[int, int] = {}


def is_client_paused(cabinet_id: int) -> bool:
    return _PAUSED_CLIENTS.get(cabinet_id, 0) > 0


@asynccontextmanager
async def pause_client_tasks(cabinet_id: int) -> AsyncIterator[None]:
    """Prevent new local jobs while replacing a key or deleting a cabinet."""
    _PAUSED_CLIENTS[cabinet_id] = _PAUSED_CLIENTS.get(cabinet_id, 0) + 1
    try:
        await cancel_client_tasks(cabinet_id)
        yield
    finally:
        remaining = _PAUSED_CLIENTS[cabinet_id] - 1
        if remaining:
            _PAUSED_CLIENTS[cabinet_id] = remaining
        else:
            _PAUSED_CLIENTS.pop(cabinet_id, None)

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

import aiohttp
from loguru import logger
from sqlalchemy import select, text

from config import settings
from database.models import AdminEventLevel, AdminEventType, AdminEvent, WorkerNode
from database.session import get_session


@dataclass
class HealthStatus:
    name: str
    url: str
    ok: bool
    status_code: int | None = None
    error: str | None = None


@dataclass
class ServiceStatus:
    name: str
    ok: bool
    details: str


class HealthMonitor:
    FAILURE_THRESHOLD = 3

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()
        self._states: dict[str, bool] = {}
        self._failures: dict[str, int] = {}

    async def start(self) -> None:
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        self._stopped.clear()
        self._task = asyncio.create_task(self._run(), name="admin-health-monitor")

    async def stop(self) -> None:
        self._stopped.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._session and not self._session.closed:
            await self._session.close()

    async def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                await self.check_and_emit()
            except Exception:
                logger.exception("Health check failed; will retry next cycle")
            await asyncio.sleep(settings.health_check_interval_seconds)

    async def check_once(self) -> list[HealthStatus]:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        statuses: list[HealthStatus] = []
        for name, url in settings.monitor_targets.items():
            try:
                async with self._session.get(url) as resp:
                    statuses.append(
                        HealthStatus(
                            name=name,
                            url=url,
                            ok=resp.status < 400,
                            status_code=resp.status,
                        )
                    )
            except Exception as exc:
                statuses.append(
                    HealthStatus(name=name, url=url, ok=False, error=f"{type(exc).__name__}: {exc}".rstrip(': '))
                )
        return statuses

    async def check_core_services(self) -> list[ServiceStatus]:
        return [
            await self.check_database(),
            await self.check_worker_api(),
            await self.check_client_bot(),
        ]

    async def check_database(self) -> ServiceStatus:
        try:
            async with get_session() as session:
                await session.execute(text("select 1"))
            return ServiceStatus("База данных", True, f"{settings.db_host}:{settings.db_port}/{settings.db_name}")
        except Exception as exc:
            return ServiceStatus("База данных", False, str(exc))

    async def check_worker_api(self) -> ServiceStatus:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))

        url = settings.backend_url.rstrip("/") + "/health"
        try:
            async with self._session.get(url) as resp:
                text_body = (await resp.text())[:200]
                details = str(resp.status) if not text_body else f"{resp.status}: {text_body}"
                return ServiceStatus("Worker API", resp.status < 400, details)
        except Exception as exc:
            return ServiceStatus("Worker API", False, f"{type(exc).__name__}: {exc}".rstrip(': '))

    async def check_client_bot(self) -> ServiceStatus:
        service_name = "wb-telegram-bot.service"
        try:
            process = await asyncio.create_subprocess_exec(
                "systemctl",
                "is-active",
                service_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
            status = stdout.decode("utf-8", "replace").strip() or stderr.decode("utf-8", "replace").strip()
            return ServiceStatus("Клиентский бот", process.returncode == 0 and status == "active", status or "-")
        except FileNotFoundError:
            return ServiceStatus("Клиентский бот", False, "systemctl недоступен")
        except Exception as exc:
            return ServiceStatus("Клиентский бот", False, str(exc))

    async def check_and_emit(self) -> None:
        statuses = list(await self.check_once())
        for item in (await self.check_worker_api(), await self.check_client_bot()):
            statuses.append(HealthStatus(item.name, "core", item.ok, error=item.details))

        # Count observations independently of whether the event transaction succeeds.
        for item in statuses:
            self._failures[item.name] = (0 if item.ok else min(
                self._failures.get(item.name, 0) + 1, self.FAILURE_THRESHOLD))

        # Также проверяем БД и пушим алёрт при недоступности (DB_CONNECTION_LOST).
        db_status = await self.check_database()
        db_state_key = "__db__"
        previous_db = self._states.get(db_state_key)
        if not db_status.ok:
            self._states[db_state_key] = False
            logger.error("Database unavailable; health monitor will retry")
            return
        next_states = dict(self._states)
        next_states[db_state_key] = True
        async with get_session() as session:
            for item in statuses:
                previous = self._states.get(item.name)
                if not item.ok and self._failures[item.name] < self.FAILURE_THRESHOLD:
                    continue
                next_states[item.name] = item.ok
                if previous == item.ok or (previous is None and item.ok):
                    continue
                event = AdminEvent(
                    event_type=(
                        AdminEventType.SERVICE_RECOVERED if item.ok else AdminEventType.SERVICE_DOWN
                    ),
                    level=(
                        AdminEventLevel.INFO if item.ok else AdminEventLevel.CRITICAL
                    ),
                    source="admin_bot.monitor",
                    title=(
                        f"Сервис восстановился: {item.name}"
                        if item.ok
                        else f"Сервис недоступен: {item.name}"
                    ),
                    message=(
                        f"{item.name} → {item.url}\n"
                        f"status={item.status_code or 'n/a'} error={item.error or '-'}"
                    ),
                    payload_json={
                        "name": item.name,
                        "url": item.url,
                        "ok": item.ok,
                        "status_code": item.status_code,
                        "error": item.error,
                    },
                )
                session.add(event)
            # DB-status emit (separately, not bound to URL targets).
            if previous_db is not None and previous_db != db_status.ok:
                event_type = (
                    AdminEventType.SERVICE_RECOVERED
                    if db_status.ok
                    else AdminEventType.DB_CONNECTION_LOST
                )
                event = AdminEvent(
                    event_type=event_type,
                    level=AdminEventLevel.INFO if db_status.ok else AdminEventLevel.CRITICAL,
                    source="admin_bot.monitor",
                    title=(
                        "База данных восстановилась"
                        if db_status.ok
                        else "База данных недоступна"
                    ),
                    message=db_status.details,
                    payload_json={"ok": db_status.ok, "details": db_status.details},
                )
                session.add(event)

        # Advance state only after the transaction commits, so failures retry.
        self._states = next_states

    @staticmethod
    async def worker_summary() -> list[WorkerNode]:
        async with get_session() as session:
            return (
                await session.execute(select(WorkerNode).order_by(WorkerNode.code.asc()))
            ).scalars().all()

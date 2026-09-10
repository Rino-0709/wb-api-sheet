from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from services.health_monitor import HealthMonitor

router = Router(name="health")


@router.message(Command("health"))
async def cmd_health(message: Message) -> None:
    workers = await HealthMonitor.worker_summary()
    monitor = HealthMonitor()
    core_statuses = await monitor.check_core_services()
    statuses = await monitor.check_once()
    await monitor.stop()

    lines = ["<b>Состояние сервисов</b>", ""]
    lines.append("<b>Основные сервисы</b>")
    for item in core_statuses:
        icon = "🟢" if item.ok else "🔴"
        lines.append(f"{icon} <b>{escape(item.name)}</b>: {escape(item.details)}")
    lines.append("")

    if workers:
        lines.append("<b>Worker nodes</b>")
        now = datetime.now(tz=timezone.utc)
        for worker in workers:
            stale = (
                worker.last_heartbeat_at is None
                or worker.last_heartbeat_at < now - timedelta(minutes=5)
            )
            icon = "🟢" if worker.is_active and not stale else "🟡" if worker.is_active else "🔴"
            heartbeat = worker.last_heartbeat_at.isoformat() if worker.last_heartbeat_at else "-"
            client_capacity = str(worker.max_clients) if worker.max_clients > 0 else "∞"
            lines.append(
                f"{icon} <b>{escape(worker.code)}</b> "
                f"clients={worker.current_clients}/{client_capacity} "
                f"heartbeat={escape(heartbeat)}"
            )
        lines.append("")

    if statuses:
        lines.append("<b>Дополнительные HTTP checks</b>")
        for item in statuses:
            icon = "🟢" if item.ok else "🔴"
            suffix = str(item.status_code) if item.status_code is not None else (item.error or "-")
            lines.append(f"{icon} {escape(item.name)}: {escape(suffix)}")

    if len(lines) == 2:
        lines.append("Пока нет данных для health-check.")

    await message.answer("\n".join(lines), parse_mode="HTML")

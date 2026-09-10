from __future__ import annotations

from typing import Any

from database.models import AdminEvent, AdminEventLevel, AdminEventType


async def create_admin_event(
    session: Any,
    *,
    event_type: AdminEventType,
    title: str,
    message: str,
    level: AdminEventLevel = AdminEventLevel.INFO,
    source: str = "telegram_bot",
    client_id: int | None = None,
    platform: str | None = "telegram",
    platform_user_id: str | None = None,
    payload_json: dict[str, Any] | None = None,
) -> AdminEvent:
    event = AdminEvent(
        event_type=event_type,
        level=level,
        source=source,
        title=title,
        message=message,
        client_id=client_id,
        platform=platform,
        platform_user_id=platform_user_id,
        payload_json=payload_json,
    )
    session.add(event)
    await session.flush()
    return event

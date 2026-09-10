"""
Admin alerting helper for the worker.

Все события пишутся в общую таблицу `admin_event` (PostgreSQL). Админ-бот
(`adminTelegramBot/services/event_dispatcher.py`) раз в N секунд читает
записи с `sent_at IS NULL` и шлёт их админам в Telegram.

Главная функция: ``raise_admin_alert``. Дедуп — по ключу
(event_type, dedup_key). Один и тот же алёрт не дублируется чаще чем
раз в DEFAULT_DEDUP_WINDOW (10 минут), чтобы шквал ошибок не превратился
в спам в чате админа.

Пример:

    from services.alerts import raise_admin_alert
    from database.models import AdminEventType, AdminEventLevel

    await raise_admin_alert(
        event_type=AdminEventType.AUTH_TOKEN_FAILED,
        title="Google OAuth токен отозван",
        message=str(exc),
        level=AdminEventLevel.CRITICAL,
        source="sheets.auth",
        dedup_key="google_oauth",
    )
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import Text, cast, select

from database.models import AdminEvent, AdminEventLevel, AdminEventType
from database.session import get_session


# По умолчанию схожий алёрт нельзя поднимать чаще раз в 10 минут.
DEFAULT_DEDUP_WINDOW = timedelta(minutes=10)


async def raise_admin_alert(
    *,
    event_type: AdminEventType,
    title: str,
    message: str,
    level: AdminEventLevel = AdminEventLevel.ERROR,
    source: str = "worker",
    dedup_key: str | None = None,
    dedup_window: timedelta = DEFAULT_DEDUP_WINDOW,
    payload: dict[str, Any] | None = None,
    spreadsheet_id: str | None = None,
) -> AdminEvent | None:
    """
    Поднять алёрт админу. Не бросает исключений — если запись в БД упала,
    лишь логирует. Это критично: алёртинг не должен сам ронять воркер.

    Returns
    -------
    AdminEvent | None
        Созданное событие, либо None если был дедуплицирован/упал в БД.
    """
    try:
        payload = dict(payload or {})
        if spreadsheet_id and "spreadsheet_id" not in payload:
            payload["spreadsheet_id"] = spreadsheet_id
        if dedup_key:
            payload.setdefault("dedup_key", dedup_key)

        async with get_session() as session:
            # Snooze check: если событие этого типа замьючено — пропускаем.
            from database.models import AdminAlertSnooze

            now = datetime.now(tz=timezone.utc)
            snooze_row = (
                await session.execute(
                    select(AdminAlertSnooze).where(
                        AdminAlertSnooze.event_type == event_type.value,
                        AdminAlertSnooze.snoozed_until > now,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if snooze_row is not None:
                logger.info(
                    f"admin_alert skipped (snoozed until "
                    f"{snooze_row.snoozed_until.isoformat()}): "
                    f"{event_type.value} | {title}"
                )
                return None

            # Дедуп: ищем такое же событие за последние dedup_window.
            # Кастуем JSON-колонку в Text и LIKE-ищем по подстроке.
            if dedup_key:
                cutoff = datetime.now(tz=timezone.utc) - dedup_window
                like_needle = f'%"dedup_key": "{dedup_key}"%'
                existing = await session.execute(
                    select(AdminEvent.id)
                    .where(
                        AdminEvent.event_type == event_type,
                        AdminEvent.created_at >= cutoff,
                        cast(AdminEvent.payload_json, Text).like(like_needle),
                    )
                    .limit(1)
                )
                if existing.first() is not None:
                    logger.debug(
                        f"admin_alert dedup'd ({event_type.value} dedup_key={dedup_key})"
                    )
                    return None

            event = AdminEvent(
                event_type=event_type,
                level=level,
                source=source,
                title=title[:255],
                message=message,
                payload_json=payload or None,
            )
            session.add(event)
            await session.flush()
            await session.commit()
            logger.warning(
                f"admin_alert raised: {event_type.value} | {title} | "
                f"level={level.value} dedup={dedup_key}"
            )
            return event
    except Exception as exc:
        # Никогда не пробрасываем — алёртинг не должен вызывать каскад.
        logger.error(f"raise_admin_alert failed silently: {exc}")
        return None

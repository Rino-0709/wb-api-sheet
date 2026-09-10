from __future__ import annotations

import csv
import io
from html import escape

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message
from sqlalchemy import func, select

from database.models import AdminEvent, ClientAccount, ClientSpreadsheet, User
from database.session import get_session

router = Router(name="clients")


@router.message(Command("clients"))
async def cmd_clients(message: Message) -> None:
    async with get_session() as session:
        total = (await session.execute(select(func.count()).select_from(ClientAccount))).scalar() or 0
        active = (
            await session.execute(
                select(func.count()).select_from(ClientAccount).where(ClientAccount.is_active == True)
            )
        ).scalar() or 0
        rows = (
            await session.execute(
                select(ClientAccount, ClientSpreadsheet)
                .outerjoin(ClientSpreadsheet, ClientSpreadsheet.client_id == ClientAccount.id)
                .order_by(ClientAccount.created_at.desc())
                .limit(15)
            )
        ).all()

    lines = [
        "<b>Клиенты</b>",
        f"Всего: <b>{total}</b>",
        f"Активных: <b>{active}</b>",
        "",
    ]
    for client, sheet in rows:
        lines.append(
            f"• <b>{escape(client.display_name or client.platform_user_id)}</b> "
            f"[{escape(client.status.value)}] "
            f"{escape(sheet.spreadsheet_id) if sheet else 'без таблицы'}"
        )
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("events"))
async def cmd_events(message: Message) -> None:
    async with get_session() as session:
        events = (
            await session.execute(
                select(AdminEvent).order_by(AdminEvent.created_at.desc()).limit(10)
            )
        ).scalars().all()

    if not events:
        await message.answer("Событий пока нет.")
        return

    lines = ["<b>Последние события</b>", ""]
    for event in events:
        lines.append(
            f"• <b>{escape(event.title)}</b>\n"
            f"{escape(event.message)}\n"
            f"<code>{escape(event.source)}</code>\n"
        )
    await message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)


@router.message(Command("export_clients"))
async def cmd_export_clients(message: Message) -> None:
    async with get_session() as session:
        rows = (
            await session.execute(
                select(ClientAccount, ClientSpreadsheet)
                .outerjoin(ClientSpreadsheet, ClientSpreadsheet.client_id == ClientAccount.id)
                .order_by(ClientAccount.created_at.asc())
            )
        ).all()

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "client_id",
            "platform",
            "platform_user_id",
            "username",
            "display_name",
            "status",
            "is_active",
            "worker_id",
            "spreadsheet_id",
            "spreadsheet_url",
            "subscription_state",
            "expires_at",
            "created_at",
        ]
    )
    for client, sheet in rows:
        writer.writerow(
            [
                client.id,
                client.platform.value,
                client.platform_user_id,
                client.platform_username or "",
                client.display_name or "",
                client.status.value,
                client.is_active,
                client.worker_id or "",
                sheet.spreadsheet_id if sheet else "",
                sheet.spreadsheet_url if sheet else "",
                "",
                "",
                client.created_at.isoformat() if client.created_at else "",
            ]
        )
    payload = buf.getvalue().encode("utf-8-sig")
    document = BufferedInputFile(payload, filename="clients_export.csv")
    await message.answer_document(document, caption="Экспорт клиентов")


@router.message(Command("find_user"))
async def cmd_find_user(message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /find_user <username>")
        return

    raw_username = parts[1].strip()
    normalized_username = raw_username.lstrip("@").strip().lower()
    if not normalized_username:
        await message.answer("Использование: /find_user <username>")
        return

    async with get_session() as session:
        user_rows = (
            await session.execute(
                select(User).where(func.lower(User.username) == normalized_username)
            )
        ).scalars().all()
        client_rows = (
            await session.execute(
                select(ClientAccount).where(func.lower(ClientAccount.platform_username) == normalized_username)
            )
        ).scalars().all()

    if not user_rows and not client_rows:
        await message.answer(
            f"Ничего не найдено для username @{escape(normalized_username)}",
            parse_mode="HTML",
        )
        return

    lines = [f"<b>Поиск по username @{escape(normalized_username)}</b>", ""]
    seen_ids: set[int] = set()

    for user in user_rows:
        seen_ids.add(int(user.telegram_id))
        display_name = " ".join(part for part in [user.first_name, user.last_name] if part).strip()
        lines.append(
            f"• user: id=<code>{user.telegram_id}</code>, "
            f"username=@{escape(user.username or normalized_username)}, "
            f"name={escape(display_name or '-')}"
        )

    for client in client_rows:
        client_id = int(client.legacy_telegram_id) if client.legacy_telegram_id is not None else None
        if client_id is not None and client_id in seen_ids:
            continue
        lines.append(
            f"• client: id=<code>{client.legacy_telegram_id if client.legacy_telegram_id is not None else '-'}</code>, "
            f"username=@{escape(client.platform_username or normalized_username)}, "
            f"name={escape(client.display_name or '-')}, "
            f"status={escape(client.status.value)}"
        )

    await message.answer("\n".join(lines), parse_mode="HTML")

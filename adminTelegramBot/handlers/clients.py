from __future__ import annotations

import csv
import io
from html import escape

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message
from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from database.models import AdminEvent, ClientAccount, UserCabinet, User
from database.session import get_session
from utils.messages import answer_html

router = Router(name="clients")

ACCOUNT_FIELDS = (User.id, User.telegram_id, User.username, User.first_name,
                  User.last_name, User.is_blocked, User.created_at)


def account_rows_query():
    cabinet_count = (select(func.count(UserCabinet.id))
                     .where(UserCabinet.telegram_id == User.telegram_id)
                     .correlate(User).scalar_subquery())
    return (select(User, cabinet_count.label("cabinet_count"))
            .options(load_only(*ACCOUNT_FIELDS))
            .order_by(User.created_at.desc(), User.id.desc()))


def account_name(user: User) -> str:
    return (" ".join(p for p in (user.first_name, user.last_name) if p).strip()
            or user.username or str(user.telegram_id))


def csv_text(value: str) -> str:
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')) else value


@router.message(Command("clients"))
async def cmd_clients(message: Message) -> None:
    async with get_session() as session:
        total = (await session.execute(select(func.count()).select_from(User))).scalar() or 0
        available = (
            await session.execute(
                select(func.count()).select_from(User).where(User.is_blocked.is_(False))
            )
        ).scalar() or 0
        cabinets = (await session.execute(select(func.count()).select_from(UserCabinet))).scalar() or 0
        rows = (await session.execute(account_rows_query().limit(15))).all()

    lines = [
        "<b>Telegram-аккаунты</b>",
        f"Всего аккаунтов: <b>{total}</b>",
        f"Не заблокированы: <b>{available}</b>",
        f"Кабинетов: <b>{cabinets}</b> — /cabinets",
        "",
    ]
    for user, cabinet_count in rows:
        lines.append(
            f"• <b>{escape(account_name(user)[:100])}</b> "
            f"TG: <code>{user.telegram_id}</code> — кабинетов: {cabinet_count}"
            + (" [заблокирован]" if user.is_blocked else "")
        )
    if total > len(rows):
        lines.append(f"Показаны последние {len(rows)} аккаунтов. Полный список: /export_clients")
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3500:
            await message.answer(chunk, parse_mode="HTML")
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await message.answer(chunk, parse_mode="HTML")


@router.message(Command("cabinets"))
async def cmd_cabinets(message: Message) -> None:
    async with get_session() as session:
        total = (await session.execute(select(func.count()).select_from(UserCabinet))).scalar() or 0
        enabled = (await session.execute(select(func.count()).select_from(UserCabinet)
                   .where(UserCabinet.is_active.is_(True)))).scalar() or 0
        rows = (await session.execute(
            select(UserCabinet, User, ClientAccount.status)
            .options(load_only(*ACCOUNT_FIELDS))
            .outerjoin(User, User.telegram_id == UserCabinet.telegram_id)
            .outerjoin(ClientAccount, ClientAccount.id == UserCabinet.client_id)
            .order_by(UserCabinet.created_at.desc(), UserCabinet.id.desc()).limit(15)
        )).all()
    header = (f"<b>Кабинеты WB</b>\nВсего: <b>{total}</b>\n"
              f"Включено: <b>{enabled}</b>\nВладельцы: /clients\n")
    parts = [header]
    for cabinet, user, status in rows:
        owner = escape(account_name(user)[:100]) if user else str(cabinet.telegram_id)
        parts.append(
            f"\n• <b>{escape((cabinet.cabinet_name or str(cabinet.id))[:100])}</b> "
            f"[{escape(status.value) if status else 'неизвестно'}]\n"
            f"Владелец: {owner}, TG: <code>{cabinet.telegram_id}</code>\n"
            f"client_id: <code>{cabinet.client_id or '-'}</code>\n"
            f"{escape(cabinet.spreadsheet_id) if cabinet.spreadsheet_id else 'без таблицы'}\n"
        )
    if total > len(rows):
        parts.append(f"\nПоказаны последние {len(rows)} кабинетов из {total}.")
    # Keep complete HTML records together and below Telegram's message limit.
    chunk = ""
    for part in parts:
        if len(chunk) + len(part) > 3500:
            await message.answer(chunk, parse_mode="HTML")
            chunk = ""
        chunk += part
    if chunk:
        await message.answer(chunk, parse_mode="HTML")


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
    await answer_html(message, "\n".join(lines), disable_web_page_preview=True)


@router.message(Command("export_clients"))
async def cmd_export_clients(message: Message) -> None:
    async with get_session() as session:
        rows = (
            await session.execute(
                account_rows_query()
            )
        ).all()

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "user_id",
            "telegram_id",
            "username",
            "display_name",
            "is_blocked",
            "cabinet_count",
            "created_at",
        ]
    )
    for user, cabinet_count in rows:
        writer.writerow(
            [
                user.id,
                user.telegram_id,
                csv_text(user.username or ""),
                csv_text(account_name(user)),
                user.is_blocked,
                cabinet_count,
                user.created_at.isoformat() if user.created_at else "",
            ]
        )
    payload = buf.getvalue().encode("utf-8-sig")
    document = BufferedInputFile(payload, filename="clients_export.csv")
    await message.answer_document(document, caption="Экспорт Telegram-аккаунтов (одна строка на аккаунт)")


@router.message(Command("find_user"))
async def cmd_find_user(message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /find_user &lt;username&gt;")
        return

    raw_username = parts[1].strip()
    normalized_username = raw_username.lstrip("@").strip().lower()
    if not normalized_username:
        await message.answer("Использование: /find_user &lt;username&gt;")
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

    await answer_html(message, "\n".join(lines))

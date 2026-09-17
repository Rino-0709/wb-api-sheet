"""Explicit on/off actions: stale Telegram buttons never toggle blindly."""
from html import escape

from aiogram import F, Router
from sqlalchemy import text

from database.session import get_session
from services.backend_service import BackendService
from services.daily_digest import digest_keyboard

router = Router(name='daily_digest')


@router.callback_query(F.data.startswith('digest_'))
async def digest_settings(call):
    parts = (call.data or '').split(':')
    try:
        cabinet_id = int(parts[1])
        if cabinet_id <= 0 or cabinet_id > 2147483647:
            raise ValueError
        if parts[0] == 'digest_set':
            if len(parts) != 3 or parts[2] not in ('0', '1'):
                raise ValueError
            desired = parts[2] == '1'
        elif parts[0] == 'digest_settings' and len(parts) == 2:
            desired = None
        else:
            raise ValueError
    except (IndexError, ValueError):
        await call.answer('Некорректная кнопка', show_alert=True)
        return
    if not call.from_user or not call.message:
        await call.answer()
        return
    await call.answer()
    backend = BackendService()
    try:
        async with get_session() as session:
            await session.execute(text('SELECT pg_advisory_xact_lock(:owner)'),
                                  {'owner': call.from_user.id})
            status = await backend.get_sheet_status(call.from_user.id, cabinet_id)
            if not status.success:
                await call.message.answer('Кабинет недоступен. Обновите список кабинетов.')
                return
            await session.execute(text('''INSERT INTO cabinet_daily_digest (cabinet_id)
                VALUES (:id) ON CONFLICT DO NOTHING'''), {'id': cabinet_id})
            if desired is not None:
                await session.execute(text('''UPDATE cabinet_daily_digest
                    SET enabled=:enabled, retry_at=NULL WHERE cabinet_id=:id'''),
                    {'id': cabinet_id, 'enabled': desired})
            enabled = (await session.execute(text(
                'SELECT enabled FROM cabinet_daily_digest WHERE cabinet_id=:id'),
                {'id': cabinet_id})).scalar()
        name = escape(status.cabinet_name or str(cabinet_id))
        note = 'включена: ежедневно с 10:00 МСК за вчера' if enabled else 'отключена'
        await call.message.answer(
            f'<b>{name}</b>\nЕжедневная сводка {note}.\nНастройка относится только к этому кабинету.',
            reply_markup=digest_keyboard(cabinet_id, enabled), parse_mode='HTML')
    except Exception:
        await call.message.answer('Не удалось подтвердить настройку. Откройте её повторно чуть позже.')
    finally:
        await backend.stop()

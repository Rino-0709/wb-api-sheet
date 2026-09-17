"""Bot-only digest API. No WB or Google requests are made here."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, text

from api.deps import verify_client_api_key
from database.models import FunnelDaily, UserSheet
from database.session import get_session
from services.daily_digest import render_digest, reporting_day

router = APIRouter(prefix='/api/v1/daily-digest', dependencies=[Depends(verify_client_api_key)])


@router.post('/due')
async def due_digests():
    now = datetime.now(timezone.utc)
    day = reporting_day(now)
    if day is None:
        return {'items': []}
    async with get_session() as session:
        await session.execute(text('''INSERT INTO cabinet_daily_digest (cabinet_id)
            SELECT id FROM user_sheets WHERE is_active AND spreadsheet_id IS NOT NULL
            ON CONFLICT DO NOTHING'''))
        rows = (await session.execute(text('''SELECT u.id AS cabinet_id, u.telegram_id AS user_id
            FROM user_sheets u JOIN cabinet_daily_digest d ON d.cabinet_id=u.id
            WHERE u.is_active AND u.spreadsheet_id IS NOT NULL
            AND u.link_available_at IS NOT NULL AND u.link_available_at <= :now
            AND d.enabled AND (d.last_report_date IS NULL OR d.last_report_date < :day)
            AND (d.retry_at IS NULL OR d.retry_at <= :now)
            ORDER BY d.last_report_date NULLS FIRST, u.id LIMIT 100'''), {'now': now, 'day': day})).mappings().all()
        return {'items': [dict(row) for row in rows]}


@router.get('/{owner_id}/{cabinet_id}')
async def get_digest(owner_id: int, cabinet_id: int):
    now = datetime.now(timezone.utc)
    day = reporting_day(now)
    if day is None:
        raise HTTPException(409, 'Daily digest starts at 10:00 Moscow time')
    async with get_session() as session:
        cabinet = (await session.execute(select(UserSheet).where(
            UserSheet.id == cabinet_id, UserSheet.telegram_id == owner_id,
            UserSheet.is_active.is_(True),
        ))).scalar_one_or_none()
        if (cabinet is None or not cabinet.spreadsheet_id or not cabinet.link_available_at
                or cabinet.link_available_at > now):
            raise HTTPException(404, 'Cabinet unavailable')
        columns = [FunnelDaily.report_date, FunnelDaily.nm_id, FunnelDaily.vendor_code,
                   FunnelDaily.order_count, FunnelDaily.order_sum, FunnelDaily.buyout_count,
                   FunnelDaily.buyout_sum, FunnelDaily.cart_count]
        rows = (await session.execute(select(*columns).where(
            FunnelDaily.spreadsheet_id == cabinet.spreadsheet_id,
            FunnelDaily.report_date.between(day - timedelta(days=7), day),
        ))).mappings().all()
        return {'report_date': day.isoformat(),
                'text': render_digest(cabinet.cabinet_name or str(cabinet.id), day, [dict(r) for r in rows])}

"""Fixed onboarding window and readiness, independent of the nightly window."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    ClientAccount, ClientPlatform, ClientSubscription, ClientSyncJob,
    SubscriptionState, SyncJobStatus, SyncJobType, UserSheet,
)


async def purchase_window(session: AsyncSession, telegram_id: int, received_at: datetime) -> tuple[date, date]:
    # Paid customers use the current subscription's activation date. Free/admin
    # onboarding has no purchase record and is anchored to the first key instead.
    purchased_at = await session.scalar(
        select(ClientSubscription.started_at)
        .join(ClientAccount, ClientAccount.id == ClientSubscription.client_id)
        .where(
            ClientAccount.platform == ClientPlatform.TELEGRAM,
            ClientAccount.platform_user_id == str(telegram_id),
            ClientSubscription.state == SubscriptionState.ACTIVE,
            ClientSubscription.started_at <= received_at,
            ClientSubscription.expires_at > received_at,
        )
        .order_by(ClientSubscription.started_at.desc()).limit(1)
    )
    anchor = purchased_at or received_at
    end = anchor.astimezone(ZoneInfo("Europe/Moscow")).date() - timedelta(days=1)
    return end - timedelta(days=89), end


async def latest_initial_job(session: AsyncSession, client_id: int) -> ClientSyncJob | None:
    return await session.scalar(
        select(ClientSyncJob).where(
            ClientSyncJob.client_id == client_id,
            ClientSyncJob.job_type == SyncJobType.INITIAL_BACKFILL,
        ).order_by(ClientSyncJob.id.desc()).limit(1)
    )


async def sheet_link_ready(session: AsyncSession, cabinet: UserSheet | None, now: datetime) -> bool:
    if not cabinet or not cabinet.spreadsheet_id or not cabinet.link_available_at:
        return False
    if cabinet.link_available_at > now:
        return False
    job = await latest_initial_job(session, cabinet.client_id)
    # Legacy cabinets without an initial job keep their existing access.
    return job is None or job.status == SyncJobStatus.COMPLETED

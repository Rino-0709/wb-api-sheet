from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database.models import (
    ClientAccount,
    ClientPlatform,
    ClientSecret,
    ClientSpreadsheet,
    ClientStatus,
    ClientSyncJob,
    ClientSyncProgress,
    SecretType,
    SyncJobStatus,
    SyncJobType,
    WorkerNode,
    UserSheet,
)


class ClientRuntimeService:
    """Small upsert helpers for the new worker/client runtime tables."""

    async def ensure_worker(self, session: AsyncSession) -> WorkerNode:
        stmt = select(WorkerNode).where(WorkerNode.code == settings.worker_code)
        worker = (await session.execute(stmt)).scalar_one_or_none()
        now = datetime.now(timezone.utc)

        if worker is None:
            worker = WorkerNode(
                code=settings.worker_code,
                label=settings.worker_label,
                api_base_url=settings.worker_api_base_url or settings.sheets_api_base_url,
                internal_base_url=settings.worker_internal_base_url or None,
                region=settings.worker_region,
                is_active=True,
                max_clients=settings.worker_max_clients,
                current_clients=0,
                last_heartbeat_at=now,
            )
            session.add(worker)
            await session.flush()
        else:
            worker.label = settings.worker_label
            worker.api_base_url = settings.worker_api_base_url or settings.sheets_api_base_url or worker.api_base_url
            worker.internal_base_url = settings.worker_internal_base_url or worker.internal_base_url
            worker.region = settings.worker_region
            worker.max_clients = settings.worker_max_clients
            worker.is_active = True
            worker.last_heartbeat_at = now

        return worker

    async def ensure_telegram_client(
        self,
        session: AsyncSession,
        *,
        telegram_id: int,
        platform_username: str | None = None,
        display_name: str | None = None,
        is_active: bool = True,
    ) -> ClientAccount:
        stmt = select(ClientAccount).where(ClientAccount.platform == ClientPlatform.TELEGRAM, ClientAccount.platform_user_id == str(telegram_id))
        client = (await session.execute(stmt)).scalar_one_or_none()

        if client is None:
            stmt = select(ClientAccount).where(
                ClientAccount.platform == ClientPlatform.TELEGRAM,
                ClientAccount.platform_user_id == str(telegram_id),
            )
            client = (await session.execute(stmt)).scalar_one_or_none()

        if client is None:
            client = ClientAccount(
                platform=ClientPlatform.TELEGRAM,
                platform_user_id=str(telegram_id),
                legacy_telegram_id=telegram_id,
                status=ClientStatus.NEW,
                is_active=is_active,
            )
            session.add(client)
            await session.flush()

        client.platform_username = platform_username or client.platform_username
        client.display_name = display_name or client.display_name
        client.is_active = is_active

        if client.worker_id is None:
            worker = await self.ensure_worker(session)
            client.worker_id = worker.id
            client.assigned_at = datetime.now(timezone.utc)

        await self.refresh_worker_counters(session)
        return client

    async def get_client_by_cabinet(self, session, cabinet_id: int):
        stmt = select(ClientAccount).join(UserSheet, UserSheet.client_id == ClientAccount.id).where(UserSheet.id == cabinet_id)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def ensure_cabinet_client(self, session, *, cabinet_id: int, is_active: bool = True):
        client = await self.get_client_by_cabinet(session, cabinet_id)
        if client is None:
            raise ValueError("Cabinet runtime is not configured")
        client.is_active = is_active
        return client

    async def upsert_client_secret(
        self,
        session: AsyncSession,
        *,
        client_id: int,
        secret_type: SecretType,
        encrypted_value: str,
    ) -> ClientSecret:
        stmt = select(ClientSecret).where(
            ClientSecret.client_id == client_id,
            ClientSecret.secret_type == secret_type,
        )
        secret = (await session.execute(stmt)).scalar_one_or_none()
        now = datetime.now(timezone.utc)

        if secret is None:
            secret = ClientSecret(
                client_id=client_id,
                secret_type=secret_type,
                encrypted_value=encrypted_value,
                is_active=True,
                last_rotated_at=now,
            )
            session.add(secret)
            await session.flush()
            return secret

        secret.encrypted_value = encrypted_value
        secret.is_active = True
        secret.last_rotated_at = now
        return secret

    async def upsert_client_spreadsheet(
        self,
        session: AsyncSession,
        *,
        client_id: int,
        spreadsheet_id: str | None,
        spreadsheet_url: str | None,
        starter_spreadsheet_id: str | None,
        status: str,
        apps_script_configured: bool | None,
    ) -> ClientSpreadsheet:
        stmt = select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client_id)
        client_sheet = (await session.execute(stmt)).scalar_one_or_none()

        if client_sheet is None:
            client_sheet = ClientSpreadsheet(
                client_id=client_id,
                spreadsheet_id=spreadsheet_id,
                spreadsheet_url=spreadsheet_url,
                starter_spreadsheet_id=starter_spreadsheet_id,
                status=status,
                apps_script_configured=bool(apps_script_configured),
            )
            session.add(client_sheet)
            await session.flush()
            return client_sheet

        client_sheet.spreadsheet_id = spreadsheet_id
        client_sheet.spreadsheet_url = spreadsheet_url
        client_sheet.starter_spreadsheet_id = starter_spreadsheet_id
        client_sheet.status = status
        if apps_script_configured is not None:
            client_sheet.apps_script_configured = apps_script_configured
        return client_sheet

    async def create_sync_job(
        self,
        session: AsyncSession,
        *,
        client_id: int,
        worker_id: int | None,
        job_type: SyncJobType,
        status: SyncJobStatus,
        target_date_from: date | None = None,
        target_date_to: date | None = None,
        error_message: str | None = None,
        summary_json: dict | None = None,
    ) -> ClientSyncJob:
        now = datetime.now(timezone.utc)
        job = ClientSyncJob(
            client_id=client_id,
            worker_id=worker_id,
            job_type=job_type,
            status=status,
            scheduled_for=now,
            target_date_from=target_date_from,
            target_date_to=target_date_to,
            started_at=now if status == SyncJobStatus.RUNNING else None,
            finished_at=now if status in {SyncJobStatus.COMPLETED, SyncJobStatus.FAILED} else None,
            attempt_count=1,
            error_message=error_message,
            summary_json=summary_json,
        )
        session.add(job)
        await session.flush()
        return job

    async def upsert_progress(
        self,
        session: AsyncSession,
        *,
        client_id: int,
        stream_key: str,
        cursor_date: date | None = None,
        cursor_int: int | None = None,
        cursor_text: str | None = None,
        checkpoint_json: dict | None = None,
    ) -> ClientSyncProgress:
        stmt = select(ClientSyncProgress).where(
            ClientSyncProgress.client_id == client_id,
            ClientSyncProgress.stream_key == stream_key,
        )
        progress = (await session.execute(stmt)).scalar_one_or_none()
        if progress is None:
            progress = ClientSyncProgress(
                client_id=client_id,
                stream_key=stream_key,
                cursor_date=cursor_date,
                cursor_int=cursor_int,
                cursor_text=cursor_text,
                checkpoint_json=checkpoint_json,
            )
            session.add(progress)
            await session.flush()
            return progress

        progress.cursor_date = cursor_date
        progress.cursor_int = cursor_int
        progress.cursor_text = cursor_text
        progress.checkpoint_json = checkpoint_json
        return progress

    async def get_client_by_telegram(
        self,
        session: AsyncSession,
        telegram_id: int,
    ) -> ClientAccount | None:
        stmt = select(ClientAccount).where(ClientAccount.platform == ClientPlatform.TELEGRAM, ClientAccount.platform_user_id == str(telegram_id))
        return (await session.execute(stmt)).scalar_one_or_none()

    async def refresh_worker_counters(self, session: AsyncSession) -> None:
        workers = (await session.execute(select(WorkerNode))).scalars().all()
        for worker in workers:
            count_stmt = select(func.count(ClientAccount.id)).where(
                ClientAccount.worker_id == worker.id,
                ClientAccount.is_active == True,
            )
            worker.current_clients = int((await session.execute(count_stmt)).scalar_one())

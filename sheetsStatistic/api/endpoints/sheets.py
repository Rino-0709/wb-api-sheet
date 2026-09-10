"""
Sheet management endpoints called by the Telegram bot.

POST /api/v1/sheets/create
  → Copy template, share, persist to DB, schedule job, trigger first fill.
  → Called by bot after user pays and sends their WB key.

POST /api/v1/sheets/deactivate
  → Mark user inactive, remove scheduled job.
  → Called by bot when subscription is cancelled or expires.

POST /api/v1/sheets/trigger-update
  → Trigger an immediate data update outside the regular schedule.

GET /api/v1/sheets/status/{telegram_id}
  → Return current sheet URL and last update timestamp.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from functools import partial
from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update

from api.deps import build_sheet_api_key, verify_api_key, verify_sheet_api_key
from config import settings
from database.models import (
    AdminEvent,
    Base,
    ClientAccount,
    ClientSecret,
    ClientSyncJob,
    ClientSyncProgress,
    ClientSpreadsheet,
    ClientStatus,
    AdCampaignDaily,
    AdCampaignFetchDay,
    FeedbackLatest,
    FinanceDetailedDaily,
    FunnelDaily,
    PaidStorageDaily,
    SecretType,
    SyncJobStatus,
    SyncJobType,
    UpdateLog,
    UserSheet,
    SupplierOrderRaw,
    SupplierSaleRaw,
    WarehouseSnapshot,
)
from database.session import get_session
from services.runtime_state import ClientRuntimeService
from services.scheduler import add_user_job, remove_user_job
from services.sheets.drive import DriveService
from services.sheets.master_builder import MasterSheetBuilder
from services.sheets.service_config import SpreadsheetServiceConfigService
from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.storage.manual_inputs_db import ManualInputsDbService
from services.storage.warehouses_db import WarehousesDbService
from services.backfill_coordinator import run_client_backfill_tick
from services.client_tasks import cancel_client_tasks
from tasks.update_job import _has_any_cached_client_data, run_update_for_user
from utils.date_utils import msk_yesterday, utc_now

router = APIRouter(prefix="/api/v1/sheets", tags=["Sheets"])
_SHAREABLE_SHEET_STATUSES = {"running", "backfilling", "ready", "key_update_required"}
_FUNNEL_SHARE_READY_STREAM = "backfill_funnel"
_FUNNEL_SHARE_READY_DAYS = 30
_RNP_SKU_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_RNP_STORE_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_RNP_CLUSTER_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_PLANNING_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_PLAN_FACT_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_DATE_DEPENDENT_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_SUPPLY_PLAN_REFRESH_TASKS: dict[str, asyncio.Task[None]] = {}
_RefreshFactory = Callable[[], Awaitable[None]]
_RNP_SKU_REFRESH_PENDING: dict[str, _RefreshFactory] = {}
_RNP_CLUSTER_REFRESH_PENDING: dict[str, _RefreshFactory] = {}
_PLANNING_REFRESH_PENDING: dict[str, _RefreshFactory] = {}
_PLAN_FACT_REFRESH_PENDING: dict[str, _RefreshFactory] = {}
_LATEST_REFRESH_DEBOUNCE_SECONDS = 0.75


async def _run_latest_refresh_queue(
    spreadsheet_id: str,
    *,
    label: str,
    tasks: dict[str, asyncio.Task[None]],
    pending: dict[str, _RefreshFactory],
) -> None:
    try:
        while True:
            # Collapse rapid selector changes before any Google Sheets write starts.
            await asyncio.sleep(_LATEST_REFRESH_DEBOUNCE_SECONDS)
            refresh_factory = pending.get(spreadsheet_id)
            if refresh_factory is None:
                return

            try:
                await refresh_factory()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    f"{label} latest refresh failed spreadsheet_id={spreadsheet_id}"
                )

            if pending.get(spreadsheet_id) is refresh_factory:
                pending.pop(spreadsheet_id, None)
                return

            logger.info(
                f"{label} refresh superseded; running latest request "
                f"spreadsheet_id={spreadsheet_id}"
            )
    finally:
        current_task = asyncio.current_task()
        if tasks.get(spreadsheet_id) is current_task:
            tasks.pop(spreadsheet_id, None)


def _schedule_latest_refresh(
    spreadsheet_id: str,
    *,
    label: str,
    refresh_factory: _RefreshFactory,
    tasks: dict[str, asyncio.Task[None]],
    pending: dict[str, _RefreshFactory],
) -> asyncio.Task[None]:
    pending[spreadsheet_id] = refresh_factory
    current_task = tasks.get(spreadsheet_id)
    if current_task and not current_task.done():
        return current_task

    task = asyncio.create_task(
        _run_latest_refresh_queue(
            spreadsheet_id,
            label=label,
            tasks=tasks,
            pending=pending,
        )
    )
    tasks[spreadsheet_id] = task
    return task


def _template_spreadsheet_id() -> str:
    return settings.client_starter_spreadsheet_id.strip()


def _clean_title_part(value: str | None) -> str:
    return " ".join(str(value or "").split()).strip()


def _client_spreadsheet_title(
    *,
    telegram_id: int,
    platform_username: str | None,
    display_name: str | None,
) -> str:
    username = _clean_title_part(platform_username) or str(telegram_id)
    display = _clean_title_part(display_name)
    suffix = f" - {display}" if display else ""
    return f"Prime Seller WB StatisticRNP— {username}{suffix}"[:240]


def _funnel_share_ready_period() -> tuple[date, date]:
    date_to = msk_yesterday()
    return date_to - timedelta(days=_FUNNEL_SHARE_READY_DAYS - 1), date_to


async def _is_funnel_share_ready(
    session,
    *,
    client_id: int | None,
    spreadsheet_id: str | None,
) -> bool:
    if not client_id or not spreadsheet_id:
        return False

    date_from, date_to = _funnel_share_ready_period()
    progress = (
        await session.execute(
            select(ClientSyncProgress).where(
                ClientSyncProgress.client_id == client_id,
                ClientSyncProgress.stream_key == _FUNNEL_SHARE_READY_STREAM,
            )
        )
    ).scalar_one_or_none()
    if progress is not None:
        checkpoint = dict(progress.checkpoint_json or {})
        if str(checkpoint.get("status") or "") == "done":
            return True

    # Compatibility fallback for already onboarded clients that may not have
    # resumable backfill checkpoints from older code versions.
    distinct_days = (
        await session.execute(
            select(func.count(func.distinct(FunnelDaily.report_date))).where(
                FunnelDaily.spreadsheet_id == spreadsheet_id,
                FunnelDaily.report_date >= date_from,
                FunnelDaily.report_date <= date_to,
            )
        )
    ).scalar_one()
    return int(distinct_days or 0) >= _FUNNEL_SHARE_READY_DAYS


async def _is_sheet_share_ready(
    session,
    *,
    client: ClientAccount | None,
    client_sheet: ClientSpreadsheet | None,
    user_sheet: UserSheet | None,
) -> bool:
    if (
        user_sheet is None
        or client is None
        or client_sheet is None
        or client_sheet.status not in _SHAREABLE_SHEET_STATUSES
    ):
        return False
    return await _is_funnel_share_ready(
        session,
        client_id=client.id,
        spreadsheet_id=user_sheet.spreadsheet_id,
    )


async def _load_sheet_ids(
    builder: MasterSheetBuilder,
    spreadsheet_id: str,
) -> dict[str, int]:
    meta = await builder._run_sync(
        builder._svc.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))",
        ).execute
    )
    return {
        sheet["properties"]["title"]: sheet["properties"]["sheetId"]
        for sheet in meta.get("sheets", [])
    }


async def _load_filtered_warehouse_names(spreadsheet_id: str) -> list[str]:
    exclude_warehouses = {
        "Всего находится на складах",
        "В пути до получателей",
        "В пути возвраты на склад WB",
    }
    return [
        name
        for name in await WarehousesDbService().get_unique_warehouse_names(spreadsheet_id)
        if name not in exclude_warehouses
    ][:21]


# ── Request / Response models ─────────────────────────────────────────────────


class CreateSheetRequest(BaseModel):
    user_id: int                            # telegram_id
    wb_api_key_encrypted: str               # Fernet-encrypted key from bot
    platform_username: str | None = None
    display_name: str | None = None


class CreateSheetResponse(BaseModel):
    sheet_url: str
    spreadsheet_id: str
    existing_sheet: bool = False


class SheetStatusResponse(BaseModel):
    telegram_id: int
    sheet_url: Optional[str]
    spreadsheet_id: Optional[str]
    last_update: Optional[datetime]
    last_status: Optional[str]
    sheet_runtime_status: Optional[str]
    share_ready: bool
    is_active: bool
    needs_key_refresh: bool = False
    apps_script_configured: bool = False


class OperatorDatasetCount(BaseModel):
    dataset: str
    rows: int


class OperatorStreamStatus(BaseModel):
    stream_key: str
    status: str
    phase: str | None = None
    cursor_date: date | None = None
    cursor_int: int | None = None
    cursor_text: str | None = None
    updated_at: datetime | None = None
    next_allowed_at: datetime | None = None
    last_rows_written: int | None = None
    last_error: str | None = None


class OperatorJobStatus(BaseModel):
    job_type: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_message: str | None = None


class OperatorSheetStatusResponse(BaseModel):
    telegram_id: int
    client_id: int | None = None
    platform_username: str | None = None
    display_name: str | None = None
    client_status: str | None = None
    sheet_runtime_status: str | None = None
    sheet_url: str | None = None
    spreadsheet_id: str | None = None
    share_ready: bool
    is_active: bool
    apps_script_configured: bool = False
    last_update: datetime | None = None
    last_update_status: str | None = None
    initial_job: OperatorJobStatus | None = None
    active_blockers: list[str] = Field(default_factory=list)
    stream_progress: list[OperatorStreamStatus] = Field(default_factory=list)
    dataset_counts: list[OperatorDatasetCount] = Field(default_factory=list)


class TriggerUpdateRequest(BaseModel):
    user_id: int


class TriggerUpdateResponse(BaseModel):
    accepted: bool
    message: str


class DeactivateRequest(BaseModel):
    user_id: int


class DeactivateResponse(BaseModel):
    deactivated: bool
    message: str


class DeleteAccountRequest(BaseModel):
    user_id: int
    service_mode: str


class DeleteAccountResponse(BaseModel):
    deleted: bool
    spreadsheet_deleted: bool
    message: str


class RefreshRnpSkuRequest(BaseModel):
    spreadsheet_id: str
    vendor_code: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    force_full: bool = False


class RefreshRnpSkuResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshRnpStoreRequest(BaseModel):
    spreadsheet_id: str


class RefreshRnpStoreResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshRnpClusterRequest(BaseModel):
    spreadsheet_id: str
    date_from: date | None = None
    date_to: date | None = None
    force_full: bool = False


class RefreshRnpClusterResponse(BaseModel):
    refreshed: bool
    message: str


class ConfigureAppsScriptRequest(BaseModel):
    spreadsheet_id: str


class ConfigureAppsScriptResponse(BaseModel):
    configured: bool
    message: str


class RefreshAbcAnalysisRequest(BaseModel):
    spreadsheet_id: str
    refresh_scope: str | None = None


class RefreshAbcAnalysisResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshHeatmapRequest(BaseModel):
    spreadsheet_id: str


class RefreshHeatmapResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshPlanningRequest(BaseModel):
    spreadsheet_id: str


class RefreshPlanningResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshPlanFactRequest(BaseModel):
    spreadsheet_id: str


class RefreshPlanFactResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshSupplyPlanRequest(BaseModel):
    spreadsheet_id: str


class RefreshSupplyPlanResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshDateDependentRequest(BaseModel):
    spreadsheet_id: str


class RefreshDateDependentResponse(BaseModel):
    refreshed: bool
    message: str


class RefreshDdsRequest(BaseModel):
    spreadsheet_id: str
    # Optional explicit year. When omitted, the year is read from B1
    # of the ДДС sheet at refresh time.
    year: int | None = None


class RefreshDdsResponse(BaseModel):
    refreshed: bool
    message: str


class ManualInputSaveRequest(BaseModel):
    spreadsheet_id: str
    entity_type: str
    entity_key: str
    field_key: str
    report_date: date
    value: Any | None = None


class ManualInputSaveResponse(BaseModel):
    saved: bool
    message: str


class ManualInputLoadRequest(BaseModel):
    spreadsheet_id: str
    entity_type: str
    entity_key: str
    field_keys: list[str] = Field(default_factory=list)


class ManualInputItem(BaseModel):
    field_key: str
    report_date: date
    value: Any | None = None


class ManualInputLoadResponse(BaseModel):
    items: list[ManualInputItem]


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post(
    "/create",
    response_model=CreateSheetResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Create a new Google Sheet for a user",
)
async def create_sheet(body: CreateSheetRequest) -> CreateSheetResponse:
    """
    Called by the Telegram bot after payment + WB key received.

    1. Ensure the master template exists.
    2. Copy template → new user spreadsheet.
    3. Make it publicly viewable (anyone with link).
    4. Persist UserSheet record in DB.
    5. Schedule the staggered daily update job.
    6. Trigger an immediate first-time data load (async, non-blocking).
    7. Return the sheet URL.
    """
    telegram_id = body.user_id
    runtime = ClientRuntimeService()
    logger.info(f"create_sheet request for telegram_id={telegram_id}")

    # ── Validate client starter template exists ─────────────────────────────
    template_spreadsheet_id = _template_spreadsheet_id()
    if not template_spreadsheet_id:
        logger.error("CLIENT_STARTER_SPREADSHEET_ID is not set in config!")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Client starter template not configured. "
                "Set CLIENT_STARTER_SPREADSHEET_ID in the server config."
            ),
        )

    # ── Check if user already has a sheet ────────────────────────────────────
    async with get_session() as session:
        stmt = select(UserSheet).where(UserSheet.telegram_id == telegram_id)
        result = await session.execute(stmt)
        existing: Optional[UserSheet] = result.scalar_one_or_none()
        client = await runtime.ensure_telegram_client(
            session,
            telegram_id=telegram_id,
            platform_username=body.platform_username,
            display_name=body.display_name,
            is_active=True,
        )
        await runtime.upsert_client_secret(
            session,
            client_id=client.id,
            secret_type=SecretType.WB_API_KEY,
            encrypted_value=body.wb_api_key_encrypted,
        )

        if existing and existing.spreadsheet_id:
            has_cached_data = await _has_any_cached_client_data(existing.spreadsheet_id)
            resume_backfill = client.status in {ClientStatus.BACKFILLING, ClientStatus.FAILED} and has_cached_data

            # Update encrypted key (user might have changed it)
            existing.wb_api_key_encrypted = body.wb_api_key_encrypted
            existing.is_active = True
            client.status = (
                ClientStatus.BACKFILLING
                if resume_backfill or not has_cached_data
                else ClientStatus.ACTIVE
            )
            await runtime.upsert_client_spreadsheet(
                session,
                client_id=client.id,
                spreadsheet_id=existing.spreadsheet_id,
                spreadsheet_url=existing.spreadsheet_url,
                starter_spreadsheet_id=template_spreadsheet_id,
                status=(
                    "backfilling"
                    if resume_backfill
                    else ("provisioning" if not has_cached_data else "ready")
                ),
                apps_script_configured=None,
            )
            logger.info(
                "Updated WB key for existing user "
                f"{telegram_id} (has_cached_data={has_cached_data}, "
                f"resume_backfill={resume_backfill})"
            )
            if settings.sheets_api_base_url:
                await SpreadsheetServiceConfigService().ensure_config(
                    spreadsheet_id=existing.spreadsheet_id,
                    api_base_url=settings.sheets_api_base_url,
                    api_key=build_sheet_api_key(existing.spreadsheet_id),
                    telegram_id=telegram_id,
                )
            await add_user_job(telegram_id)
            if client.status == ClientStatus.BACKFILLING:
                asyncio.create_task(run_client_backfill_tick(telegram_id))
            else:
                asyncio.create_task(run_update_for_user(telegram_id))
            client_sheet = (
                await session.execute(
                    select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id)
                )
            ).scalar_one_or_none()
            share_ready = await _is_sheet_share_ready(
                session,
                client=client,
                client_sheet=client_sheet,
                user_sheet=existing,
            )
            return CreateSheetResponse(
                sheet_url=(existing.spreadsheet_url or "") if share_ready else "",
                spreadsheet_id=existing.spreadsheet_id,
                existing_sheet=True,
            )

    # ── Copy master template ──────────────────────────────────────────────────
    drive = DriveService()
    try:
        spreadsheet_id = await drive.copy_template(
            template_spreadsheet_id=template_spreadsheet_id,
            new_title=_client_spreadsheet_title(
                telegram_id=telegram_id,
                platform_username=body.platform_username,
                display_name=body.display_name,
            ),
        )
        await drive.prepare_client_copy(spreadsheet_id)
        builder = MasterSheetBuilder()
        await apply_prototype_tab_layout(builder._svc, spreadsheet_id)
        sheet_url = await drive.make_public_view(spreadsheet_id)
        if settings.sheets_api_base_url:
            await SpreadsheetServiceConfigService().ensure_config(
                spreadsheet_id=spreadsheet_id,
                api_base_url=settings.sheets_api_base_url,
                api_key=build_sheet_api_key(spreadsheet_id),
                telegram_id=telegram_id,
            )
    except Exception as exc:
        logger.error(f"Failed to copy template for user {telegram_id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create Google Sheet: {exc}",
        )

    # ── Save to DB ────────────────────────────────────────────────────────────
    async with get_session() as session:
        client = await runtime.ensure_telegram_client(
            session,
            telegram_id=telegram_id,
            platform_username=body.platform_username,
            display_name=body.display_name,
            is_active=True,
        )
        stmt = select(UserSheet).where(UserSheet.telegram_id == telegram_id)
        result = await session.execute(stmt)
        existing: Optional[UserSheet] = result.scalar_one_or_none()
        user_sheet = UserSheet(
            telegram_id=telegram_id,
            spreadsheet_id=spreadsheet_id,
            spreadsheet_url=sheet_url,
            wb_api_key_encrypted=body.wb_api_key_encrypted,
            is_active=True,
            update_offset_minutes=telegram_id % 1440,
        )
        if existing is None:
            session.add(user_sheet)
        else:
            user_sheet = existing
            user_sheet.spreadsheet_id = spreadsheet_id
            user_sheet.spreadsheet_url = sheet_url
            user_sheet.wb_api_key_encrypted = body.wb_api_key_encrypted
            user_sheet.is_active = True
            user_sheet.update_offset_minutes = telegram_id % 1440
        client.status = ClientStatus.BACKFILLING
        await runtime.upsert_client_secret(
            session,
            client_id=client.id,
            secret_type=SecretType.WB_API_KEY,
            encrypted_value=body.wb_api_key_encrypted,
        )
        await runtime.upsert_client_spreadsheet(
            session,
            client_id=client.id,
            spreadsheet_id=spreadsheet_id,
            spreadsheet_url=sheet_url,
            starter_spreadsheet_id=template_spreadsheet_id,
            status="provisioning",
            apps_script_configured=False,
            )
        await runtime.create_sync_job(
            session,
            client_id=client.id,
            worker_id=client.worker_id,
            job_type=SyncJobType.INITIAL_BACKFILL,
            status=SyncJobStatus.QUEUED,
        )

    logger.info(f"UserSheet created for telegram_id={telegram_id}: {spreadsheet_id}")

    # ── Schedule daily update ─────────────────────────────────────────────────
    await add_user_job(telegram_id)

    # ── Trigger immediate first-time backfill (fire-and-forget) ──────────────
    asyncio.create_task(run_client_backfill_tick(telegram_id))
    logger.info(f"Triggered immediate first-time backfill for {telegram_id}")

    return CreateSheetResponse(
        sheet_url=sheet_url,
        spreadsheet_id=spreadsheet_id,
    )


@router.post(
    "/configure-apps-script",
    response_model=ConfigureAppsScriptResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Mark spreadsheet as using bound Apps Script installable triggers",
)
async def configure_apps_script(body: ConfigureAppsScriptRequest) -> ConfigureAppsScriptResponse:
    spreadsheet_id = (body.spreadsheet_id or "").strip()
    if not spreadsheet_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="spreadsheet_id is required",
        )

    async with get_session() as session:
        stmt = (
            select(ClientSpreadsheet, ClientAccount)
            .join(ClientAccount, ClientAccount.id == ClientSpreadsheet.client_id)
            .where(ClientSpreadsheet.spreadsheet_id == spreadsheet_id)
        )
        row = (await session.execute(stmt)).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Spreadsheet {spreadsheet_id} not found",
            )

        client_sheet, client = row
        client_sheet.apps_script_configured = True
        await session.commit()

    logger.info(
        "configure-apps-script: enabled trigger mode "
        f"spreadsheet_id={spreadsheet_id} telegram_id={client.legacy_telegram_id}"
    )
    return ConfigureAppsScriptResponse(
        configured=True,
        message="Apps Script trigger mode enabled",
    )


@router.get(
    "/status/{telegram_id}",
    response_model=SheetStatusResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Get sheet status for a user",
)
async def get_sheet_status(telegram_id: int) -> SheetStatusResponse:
    """Return current sheet URL and last update info for a user."""
    async with get_session() as session:
        runtime = ClientRuntimeService()
        stmt = select(UserSheet).where(UserSheet.telegram_id == telegram_id)
        result = await session.execute(stmt)
        user_sheet: Optional[UserSheet] = result.scalar_one_or_none()

        if user_sheet is None:
            return SheetStatusResponse(
                telegram_id=telegram_id,
                sheet_url=None,
                spreadsheet_id=None,
                last_update=None,
                last_status=None,
                sheet_runtime_status=None,
                share_ready=False,
                is_active=False,
                apps_script_configured=False,
            )

        client = await runtime.get_client_by_telegram(session, telegram_id)
        client_sheet: Optional[ClientSpreadsheet] = None
        if client is not None:
            client_sheet = (
                await session.execute(
                    select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id)
                )
            ).scalar_one_or_none()

        # Get last update log
        log_stmt = (
            select(UpdateLog)
            .where(UpdateLog.user_sheet_id == user_sheet.id)
            .order_by(UpdateLog.started_at.desc())
            .limit(1)
        )
        log_result = await session.execute(log_stmt)
        last_log: Optional[UpdateLog] = log_result.scalar_one_or_none()

        share_ready = await _is_sheet_share_ready(
            session,
            client=client,
            client_sheet=client_sheet,
            user_sheet=user_sheet,
        )

        return SheetStatusResponse(
            telegram_id=telegram_id,
            sheet_url=user_sheet.spreadsheet_url if share_ready else None,
            spreadsheet_id=user_sheet.spreadsheet_id,
            last_update=last_log.finished_at if last_log else None,
            last_status=last_log.status.value if last_log else None,
            sheet_runtime_status=client_sheet.status if client_sheet else None,
            share_ready=share_ready,
            is_active=user_sheet.is_active,
            needs_key_refresh=bool(client_sheet and client_sheet.status == "key_update_required"),
            apps_script_configured=bool(client_sheet and client_sheet.apps_script_configured),
        )


def _checkpoint_next_allowed_at(checkpoint: dict[str, Any] | None) -> datetime | None:
    if not checkpoint:
        return None
    raw_value = checkpoint.get("next_allowed_at")
    if raw_value in (None, "", 0, 0.0):
        return None
    try:
        return datetime.fromtimestamp(float(raw_value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


async def _load_dataset_counts(
    session,
    spreadsheet_id: str | None,
) -> list[OperatorDatasetCount]:
    if not spreadsheet_id:
        return []

    datasets = [
        ("funnel_daily", FunnelDaily),
        ("supplier_sale_raw", SupplierSaleRaw),
        ("supplier_order_raw", SupplierOrderRaw),
        ("finance_detailed_daily", FinanceDetailedDaily),
        ("warehouse_snapshot", WarehouseSnapshot),
        ("paid_storage_daily", PaidStorageDaily),
        ("feedback_latest", FeedbackLatest),
        ("ad_campaign_daily", AdCampaignDaily),
        ("ad_campaign_fetch_day", AdCampaignFetchDay),
    ]
    result: list[OperatorDatasetCount] = []
    for dataset_name, model in datasets:
        rows = (
            await session.execute(
                select(func.count()).select_from(model).where(model.spreadsheet_id == spreadsheet_id)
            )
        ).scalar_one()
        result.append(OperatorDatasetCount(dataset=dataset_name, rows=int(rows or 0)))
    return result


@router.get(
    "/operator-status/{telegram_id}",
    response_model=OperatorSheetStatusResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Extended operator status for onboarding/backfill diagnostics",
)
async def get_operator_sheet_status(telegram_id: int) -> OperatorSheetStatusResponse:
    async with get_session() as session:
        runtime = ClientRuntimeService()
        user_sheet = (
            await session.execute(select(UserSheet).where(UserSheet.telegram_id == telegram_id))
        ).scalar_one_or_none()
        if user_sheet is None:
            return OperatorSheetStatusResponse(
                telegram_id=telegram_id,
                share_ready=False,
                is_active=False,
            )

        client = await runtime.get_client_by_telegram(session, telegram_id)
        client_sheet: ClientSpreadsheet | None = None
        if client is not None:
            client_sheet = (
                await session.execute(
                    select(ClientSpreadsheet).where(ClientSpreadsheet.client_id == client.id)
                )
            ).scalar_one_or_none()

        last_log = (
            await session.execute(
                select(UpdateLog)
                .where(UpdateLog.user_sheet_id == user_sheet.id)
                .order_by(UpdateLog.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        initial_job: ClientSyncJob | None = None
        progress_rows: list[ClientSyncProgress] = []
        if client is not None:
            initial_job = (
                await session.execute(
                    select(ClientSyncJob)
                    .where(
                        ClientSyncJob.client_id == client.id,
                        ClientSyncJob.job_type == SyncJobType.INITIAL_BACKFILL,
                    )
                    .order_by(ClientSyncJob.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            progress_rows = list(
                (
                    await session.execute(
                        select(ClientSyncProgress)
                        .where(ClientSyncProgress.client_id == client.id)
                        .order_by(ClientSyncProgress.stream_key.asc())
                    )
                ).scalars().all()
            )

        stream_progress: list[OperatorStreamStatus] = []
        active_blockers: list[str] = []
        for progress in progress_rows:
            checkpoint = dict(progress.checkpoint_json or {})
            status_value = str(checkpoint.get("status") or "queued")
            last_error = str(checkpoint.get("last_error") or "").strip() or None
            stream_progress.append(
                OperatorStreamStatus(
                    stream_key=progress.stream_key,
                    status=status_value,
                    phase=str(checkpoint.get("phase") or "").strip() or None,
                    cursor_date=progress.cursor_date,
                    cursor_int=progress.cursor_int,
                    cursor_text=progress.cursor_text,
                    updated_at=progress.updated_at,
                    next_allowed_at=_checkpoint_next_allowed_at(checkpoint),
                    last_rows_written=(
                        int(checkpoint["last_rows_written"])
                        if checkpoint.get("last_rows_written") is not None
                        else None
                    ),
                    last_error=last_error,
                )
            )
            if status_value in {
                SyncJobStatus.RATE_LIMITED.value,
                SyncJobStatus.FAILED.value,
            }:
                details = progress.stream_key
                if last_error:
                    details += f": {last_error[:180]}"
                active_blockers.append(details)

        dataset_counts = await _load_dataset_counts(session, user_sheet.spreadsheet_id)

        share_ready = await _is_sheet_share_ready(
            session,
            client=client,
            client_sheet=client_sheet,
            user_sheet=user_sheet,
        )

        return OperatorSheetStatusResponse(
            telegram_id=telegram_id,
            client_id=client.id if client else None,
            platform_username=client.platform_username if client else None,
            display_name=client.display_name if client else None,
            client_status=client.status.value if client else None,
            sheet_runtime_status=client_sheet.status if client_sheet else None,
            sheet_url=user_sheet.spreadsheet_url if share_ready else None,
            spreadsheet_id=user_sheet.spreadsheet_id,
            share_ready=share_ready,
            is_active=user_sheet.is_active,
            apps_script_configured=bool(client_sheet and client_sheet.apps_script_configured),
            last_update=last_log.finished_at if last_log else None,
            last_update_status=last_log.status.value if last_log else None,
            initial_job=(
                OperatorJobStatus(
                    job_type=initial_job.job_type.value,
                    status=initial_job.status.value,
                    started_at=initial_job.started_at,
                    finished_at=initial_job.finished_at,
                    error_message=initial_job.error_message,
                )
                if initial_job
                else None
            ),
            active_blockers=active_blockers,
            stream_progress=stream_progress,
            dataset_counts=dataset_counts,
        )


@router.post(
    "/trigger-update",
    response_model=TriggerUpdateResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Trigger immediate data update for a user",
)
async def trigger_update(body: TriggerUpdateRequest) -> TriggerUpdateResponse:
    """
    Trigger an immediate update outside the regular schedule.
    Returns immediately (fire-and-forget).
    """
    telegram_id = body.user_id

    async with get_session() as session:
        stmt = select(UserSheet).where(UserSheet.telegram_id == telegram_id)
        result = await session.execute(stmt)
        user_sheet: Optional[UserSheet] = result.scalar_one_or_none()

    if user_sheet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User {telegram_id} not found",
        )

    asyncio.create_task(run_update_for_user(telegram_id))
    return TriggerUpdateResponse(
        accepted=True,
        message=f"Update job started for user {telegram_id}",
    )


@router.post(
    "/deactivate",
    response_model=DeactivateResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Deactivate a user (subscription cancelled)",
)
async def deactivate_user(body: DeactivateRequest) -> DeactivateResponse:
    """
    Called by the Telegram bot when a subscription expires or is cancelled.

    - Marks the user as inactive in the DB (data is kept).
    - Removes the daily scheduled update job.
    - The sheet URL remains valid (user can still view their data).
    """
    telegram_id = body.user_id
    runtime = ClientRuntimeService()

    async with get_session() as session:
        stmt = select(UserSheet).where(UserSheet.telegram_id == telegram_id)
        result = await session.execute(stmt)
        user_sheet: Optional[UserSheet] = result.scalar_one_or_none()

        if user_sheet is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User {telegram_id} not found",
            )

        if not user_sheet.is_active:
            return DeactivateResponse(
                deactivated=False,
                message=f"User {telegram_id} was already inactive",
            )

        user_sheet.is_active = False
        client = await runtime.get_client_by_telegram(session, telegram_id)
        if client is not None:
            client.is_active = False
            client.status = ClientStatus.PAUSED_NONPAYMENT
            if client.spreadsheets:
                client.spreadsheets[0].status = "paused"

    remove_user_job(telegram_id)
    logger.info(f"Deactivated user {telegram_id} and removed scheduled job")

    return DeactivateResponse(
        deactivated=True,
        message=f"User {telegram_id} deactivated — scheduled updates stopped",
    )


async def _cancel_spreadsheet_refresh_tasks(spreadsheet_id: str) -> int:
    task_maps = (
        _RNP_SKU_REFRESH_TASKS,
        _RNP_STORE_REFRESH_TASKS,
        _RNP_CLUSTER_REFRESH_TASKS,
        _PLANNING_REFRESH_TASKS,
        _PLAN_FACT_REFRESH_TASKS,
        _DATE_DEPENDENT_REFRESH_TASKS,
        _SUPPLY_PLAN_REFRESH_TASKS,
    )
    pending_maps = (
        _RNP_SKU_REFRESH_PENDING,
        _RNP_CLUSTER_REFRESH_PENDING,
        _PLANNING_REFRESH_PENDING,
        _PLAN_FACT_REFRESH_PENDING,
    )
    for pending in pending_maps:
        pending.pop(spreadsheet_id, None)

    tasks: set[asyncio.Task] = set()
    for task_map in task_maps:
        task = task_map.pop(spreadsheet_id, None)
        if task is not None and not task.done():
            tasks.add(task)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return len(tasks)


def _spreadsheet_data_tables():
    """Return every modeled per-spreadsheet data table, including future ones."""
    excluded = {"user_sheets", "client_spreadsheet"}
    return tuple(
        table
        for table in reversed(Base.metadata.sorted_tables)
        if "spreadsheet_id" in table.c and table.name not in excluded
    )


@router.post(
    "/delete-account",
    response_model=DeleteAccountResponse,
    dependencies=[Depends(verify_api_key)],
    summary="Permanently delete a free RNP account and all of its data",
)
async def delete_account(body: DeleteAccountRequest) -> DeleteAccountResponse:
    if body.service_mode != "free_rnp":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This deletion flow is restricted to the free RNP service",
        )

    telegram_id = body.user_id
    runtime = ClientRuntimeService()
    remove_user_job(telegram_id)

    # Revoke credentials first. Any concurrent or cached Apps Script request
    # is rejected before we start deleting rows and the Drive file.
    async with get_session() as session:
        user_sheet = (
            await session.execute(
                select(UserSheet).where(UserSheet.telegram_id == telegram_id)
            )
        ).scalar_one_or_none()
        client = await runtime.get_client_by_telegram(session, telegram_id)

        spreadsheet_id = user_sheet.spreadsheet_id if user_sheet else None
        client_id = client.id if client else None

        if user_sheet is not None:
            user_sheet.is_active = False
            user_sheet.wb_api_key_encrypted = None

        if client is not None:
            await session.execute(
                delete(ClientSecret).where(ClientSecret.client_id == client.id)
            )
            await session.execute(
                update(ClientSyncJob)
                .where(
                    ClientSyncJob.client_id == client.id,
                    ClientSyncJob.status.in_(
                        (
                            SyncJobStatus.QUEUED,
                            SyncJobStatus.RUNNING,
                            SyncJobStatus.RATE_LIMITED,
                        )
                    ),
                )
                .values(
                    status=SyncJobStatus.CANCELED,
                    finished_at=utc_now(),
                    error_message="Account deleted by user",
                )
            )

    canceled_tasks = await cancel_client_tasks(telegram_id)
    if spreadsheet_id:
        canceled_tasks += await _cancel_spreadsheet_refresh_tasks(spreadsheet_id)

    spreadsheet_deleted = False
    if spreadsheet_id:
        try:
            await DriveService().delete_file(spreadsheet_id)
            spreadsheet_deleted = True
        except Exception as exc:
            response_status = getattr(getattr(exc, "resp", None), "status", None)
            if response_status == 404:
                spreadsheet_deleted = True
            else:
                logger.exception(
                    f"Could not delete spreadsheet {spreadsheet_id} "
                    f"for telegram_id={telegram_id}"
                )
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=(
                        "Updates and credentials were disabled, but the Google "
                        "spreadsheet could not be deleted. Retry the operation."
                    ),
                ) from exc

    async with get_session() as session:
        if spreadsheet_id:
            for table in _spreadsheet_data_tables():
                await session.execute(
                    delete(table).where(table.c.spreadsheet_id == spreadsheet_id)
                )

        if client_id is not None:
            await session.execute(
                delete(AdminEvent).where(
                    or_(
                        AdminEvent.client_id == client_id,
                        AdminEvent.platform_user_id == str(telegram_id),
                    )
                )
            )

        await session.execute(
            delete(UserSheet).where(UserSheet.telegram_id == telegram_id)
        )

    logger.info(
        f"Deleted free RNP account telegram_id={telegram_id}; "
        f"spreadsheet_deleted={spreadsheet_deleted}; canceled_tasks={canceled_tasks}"
    )
    return DeleteAccountResponse(
        deleted=True,
        spreadsheet_deleted=spreadsheet_deleted,
        message=f"Account {telegram_id} and its data were permanently deleted",
    )


async def refresh_rnp_sku_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    vendor_code: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    force_full: bool = False,
    builder: MasterSheetBuilder | None = None,
    warehouse_names_override: list[str] | None = None,
    sheet_ids: dict[str, int] | None = None,
) -> None:
    """Rebuild 'РНП по SKU' for the given spreadsheet via the new
    `RnpSkuBuilder` (single-pass constructor).

    Most legacy parameters are accepted but ignored:
    - `force_full`: the new builder always runs the same idempotent path.
    - `warehouse_names_override`: the new builder picks top-21 warehouses
      from DB metrics — overrides are no longer needed.
    - `sheet_ids`: not needed; the builder resolves the sheetId by name.
    - `builder`: not needed; the new builder owns its Sheets client.
    """
    from services.sheets.rnp_sku_builder import Period, RnpSkuBuilder

    # Choose the SKU. If caller didn't pass one, read B1 from the sheet.
    if not vendor_code:
        svc = MasterSheetBuilder()._svc
        loop = asyncio.get_event_loop()
        resp = await loop.run_in_executor(
            None,
            lambda: svc.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range="'РНП по SKU'!B1",
            ).execute(),
        )
        rows = resp.get("values", [])
        vendor_code = (str(rows[0][0]) if rows and rows[0] else "").strip()

    if not vendor_code:
        logger.warning(
            f"refresh-rnp-sku: no vendor_code for {spreadsheet_id}; nothing to rebuild"
        )
        return

    period: Period | None = None
    if date_from is not None and date_to is not None:
        period = Period(date_from=date_from, date_to=date_to)

    rnp_builder = RnpSkuBuilder()
    await rnp_builder.rebuild(spreadsheet_id, vendor_code, period=period)


async def run_rnp_sku_refresh_in_background(body: RefreshRnpSkuRequest) -> None:
    try:
        await refresh_rnp_sku_sheet_for_spreadsheet(
            body.spreadsheet_id,
            vendor_code=body.vendor_code,
            date_from=body.date_from,
            date_to=body.date_to,
            force_full=body.force_full,
        )
        logger.info(
            "refresh-rnp-sku background complete "
            f"spreadsheet_id={body.spreadsheet_id} vendor_code={body.vendor_code!r}"
        )
    except asyncio.CancelledError:
        logger.info(
            "refresh-rnp-sku background cancelled "
            f"spreadsheet_id={body.spreadsheet_id} vendor_code={body.vendor_code!r}"
        )
        raise
    except Exception:
        logger.exception(
            "refresh-rnp-sku background failed "
            f"spreadsheet_id={body.spreadsheet_id} vendor_code={body.vendor_code!r}"
        )


async def refresh_rnp_store_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    force_full: bool = False,
    builder: MasterSheetBuilder | None = None,
    sheet_ids: dict[str, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    warehouse_names_override: list[str] | None = None,
) -> None:
    builder = builder or MasterSheetBuilder()
    sheet_ids = sheet_ids or await _load_sheet_ids(builder, spreadsheet_id)
    rnp_store_sheet_id = sheet_ids.get("РНП по кабинету")
    if rnp_store_sheet_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sheet 'РНП по кабинету' not found",
        )

    if date_from is None or date_to is None:
        date_from, date_to = await builder._read_date_config(spreadsheet_id)
    await builder._create_rnp_store_sheet(
        spreadsheet_id,
        rnp_store_sheet_id,
        date_from,
        date_to,
        fast_values_only=not force_full,
        warehouse_names_override=warehouse_names_override,
    )


async def run_rnp_store_refresh_in_background(body: RefreshRnpStoreRequest) -> None:
    try:
        await refresh_rnp_store_sheet_for_spreadsheet(body.spreadsheet_id)
        logger.info(
            "refresh-rnp-store background complete "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    except asyncio.CancelledError:
        logger.info(
            "refresh-rnp-store background cancelled "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
        raise
    except Exception:
        logger.exception(
            "refresh-rnp-store background failed "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    finally:
        current_task = asyncio.current_task()
        if _RNP_STORE_REFRESH_TASKS.get(body.spreadsheet_id) is current_task:
            _RNP_STORE_REFRESH_TASKS.pop(body.spreadsheet_id, None)


async def refresh_rnp_cluster_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    force_full: bool = False,
    builder: MasterSheetBuilder | None = None,
    sheet_ids: dict[str, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    builder = builder or MasterSheetBuilder()
    sheet_ids = sheet_ids or await _load_sheet_ids(builder, spreadsheet_id)
    rnp_cluster_sheet_id = sheet_ids.get("РНП по склейке")
    if rnp_cluster_sheet_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sheet 'РНП по склейке' not found",
        )

    if date_from is None or date_to is None:
        date_from, date_to = await builder._read_date_config(spreadsheet_id)

    await builder._create_rnp_cluster_sheet(
        spreadsheet_id,
        rnp_cluster_sheet_id,
        date_from,
        date_to,
        fast_values_only=not force_full,
        skip_formatting=True,
    )


async def run_rnp_cluster_refresh_in_background(
    spreadsheet_id: str,
    *,
    force_full: bool = False,
    builder: MasterSheetBuilder | None = None,
    sheet_ids: dict[str, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    log_context: str = "endpoint",
) -> None:
    try:
        await refresh_rnp_cluster_sheet_for_spreadsheet(
            spreadsheet_id,
            force_full=force_full,
            builder=builder,
            sheet_ids=sheet_ids,
            date_from=date_from,
            date_to=date_to,
        )
        logger.info(
            "refresh-rnp-cluster background complete "
            f"spreadsheet_id={spreadsheet_id} context={log_context}"
        )
    except asyncio.CancelledError:
        logger.info(
            "refresh-rnp-cluster background cancelled "
            f"spreadsheet_id={spreadsheet_id} context={log_context}"
        )
        raise
    except Exception:
        logger.exception(
            "refresh-rnp-cluster background failed "
            f"spreadsheet_id={spreadsheet_id} context={log_context}"
        )
        raise


def start_rnp_cluster_refresh_task(
    spreadsheet_id: str,
    *,
    force_full: bool = False,
    builder: MasterSheetBuilder | None = None,
    sheet_ids: dict[str, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    log_context: str = "endpoint",
) -> asyncio.Task[None]:
    return _schedule_latest_refresh(
        spreadsheet_id,
        label="refresh-rnp-cluster",
        refresh_factory=partial(
            run_rnp_cluster_refresh_in_background,
            spreadsheet_id,
            force_full=force_full,
            builder=builder,
            sheet_ids=sheet_ids,
            date_from=date_from,
            date_to=date_to,
            log_context=log_context,
        ),
        tasks=_RNP_CLUSTER_REFRESH_TASKS,
        pending=_RNP_CLUSTER_REFRESH_PENDING,
    )


async def refresh_abc_analysis_sheet_for_spreadsheet(spreadsheet_id: str, refresh_scope: str = "all") -> None:
    logger.info(
        "refresh-abc-analysis skipped: sheet is disabled in the shortened template "
        f"spreadsheet_id={spreadsheet_id} refresh_scope={refresh_scope}"
    )


async def refresh_heatmap_sheet_for_spreadsheet(spreadsheet_id: str) -> None:
    logger.info(
        "refresh-heatmap skipped: sheet is disabled in the shortened template "
        f"spreadsheet_id={spreadsheet_id}"
    )


async def refresh_planning_sheet_for_spreadsheet(spreadsheet_id: str) -> None:
    from scripts.build_planning_sheet import DEFAULT_TEMPLATE_JSON, main as build_planning_sheet

    await build_planning_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id: str) -> None:
    from scripts.build_plan_fact_sheet import DEFAULT_TEMPLATE_JSON, main as build_plan_fact_sheet

    await build_plan_fact_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def run_planning_refresh_in_background(spreadsheet_id: str) -> None:
    try:
        await refresh_planning_sheet_for_spreadsheet(spreadsheet_id)
        logger.info(
            f"refresh-planning background complete spreadsheet_id={spreadsheet_id}"
        )
    except asyncio.CancelledError:
        logger.info(
            f"refresh-planning background cancelled spreadsheet_id={spreadsheet_id}"
        )
        raise
    except Exception:
        logger.exception(
            f"refresh-planning background failed spreadsheet_id={spreadsheet_id}"
        )
        raise


async def run_plan_fact_refresh_in_background(spreadsheet_id: str) -> None:
    try:
        await refresh_plan_fact_sheet_for_spreadsheet(spreadsheet_id)
        logger.info(
            f"refresh-plan-fact background complete spreadsheet_id={spreadsheet_id}"
        )
    except asyncio.CancelledError:
        logger.info(
            f"refresh-plan-fact background cancelled spreadsheet_id={spreadsheet_id}"
        )
        raise
    except Exception:
        logger.exception(
            f"refresh-plan-fact background failed spreadsheet_id={spreadsheet_id}"
        )
        raise


async def refresh_supply_plan_sheet_for_spreadsheet(spreadsheet_id: str) -> None:
    from scripts.build_supply_plan_sheet import DEFAULT_TEMPLATE_JSON, main as build_supply_plan_sheet

    await build_supply_plan_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_ad_expenses_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    from scripts.build_ad_expenses_sheet import (
        DEFAULT_TEMPLATE_JSON,
        main as build_ad_expenses_sheet,
        rebuild_date_range as rebuild_ad_expenses_date_range,
    )

    if date_from is not None and date_to is not None:
        await rebuild_ad_expenses_date_range(
            spreadsheet_id,
            date_from=date_from,
            date_to=date_to,
            template_json=DEFAULT_TEMPLATE_JSON,
        )
    else:
        await build_ad_expenses_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_drr_dynamics_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    from scripts.build_drr_dynamics_sheet import (
        DEFAULT_TEMPLATE_JSON,
        main as build_drr_dynamics_sheet,
        rebuild_date_range as rebuild_drr_dynamics_date_range,
    )

    if date_from is not None and date_to is not None:
        await rebuild_drr_dynamics_date_range(
            spreadsheet_id,
            date_from=date_from,
            date_to=date_to,
            template_json=DEFAULT_TEMPLATE_JSON,
        )
    else:
        await build_drr_dynamics_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_spp_dynamics_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    from scripts.build_spp_dynamics_sheet import (
        DEFAULT_TEMPLATE_JSON,
        main as build_spp_dynamics_sheet,
        rebuild_date_range as rebuild_spp_dynamics_date_range,
    )

    if date_from is not None and date_to is not None:
        await rebuild_spp_dynamics_date_range(
            spreadsheet_id,
            date_from=date_from,
            date_to=date_to,
            template_json=DEFAULT_TEMPLATE_JSON,
        )
    else:
        await build_spp_dynamics_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_warehouse_accounting_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    from scripts.build_warehouse_accounting_sheet import (
        DEFAULT_TEMPLATE_JSON,
        main as build_warehouse_accounting_sheet,
        rebuild_date_range as rebuild_warehouse_accounting_date_range,
    )

    if date_from is not None and date_to is not None:
        await rebuild_warehouse_accounting_date_range(
            spreadsheet_id,
            date_from=date_from,
            date_to=date_to,
            template_json=DEFAULT_TEMPLATE_JSON,
        )
    else:
        await build_warehouse_accounting_sheet(DEFAULT_TEMPLATE_JSON, spreadsheet_id)


async def refresh_dds_sheet_for_spreadsheet(
    spreadsheet_id: str,
    *,
    year: int | None = None,
) -> None:
    logger.info(
        "refresh-dds skipped: sheet is disabled in the shortened template "
        f"spreadsheet_id={spreadsheet_id} year={year}"
    )


async def refresh_date_dependent_sheets_for_spreadsheet(spreadsheet_id: str) -> None:
    builder = MasterSheetBuilder()
    sheet_ids = await _load_sheet_ids(builder, spreadsheet_id)
    date_from, date_to = await builder._read_date_config(spreadsheet_id)
    warehouse_names = await _load_filtered_warehouse_names(spreadsheet_id)
    refresh_steps = [
        (
            "РНП по кабинету",
            lambda sid: refresh_rnp_store_sheet_for_spreadsheet(
                sid,
                force_full=True,
                builder=builder,
                sheet_ids=sheet_ids,
                date_from=date_from,
                date_to=date_to,
                warehouse_names_override=warehouse_names,
            ),
        ),
        (
            "РНП по SKU",
            lambda sid: refresh_rnp_sku_sheet_for_spreadsheet(
                sid,
                builder=builder,
                # Don't pass date_from/date_to here — RnpSkuBuilder reads
                # the period from 'Дата!B3:C3' itself and clamps it to
                # the selected month. Master's _read_date_config returns
                # (start_of_selected_month, today-1), which would let us
                # paint May's tail onto the April sheet. Bug fix 2026-05-17.
                warehouse_names_override=warehouse_names,
                sheet_ids=sheet_ids,
            ),
        ),
    ]
    total_started_at = asyncio.get_running_loop().time()
    for step_index, (sheet_name, refresh_func) in enumerate(refresh_steps, start=1):
        step_started_at = asyncio.get_running_loop().time()
        logger.info(
            "refresh-date-dependent step start "
            f"spreadsheet_id={spreadsheet_id} "
            f"step={step_index}/{len(refresh_steps)} "
            f"sheet={sheet_name!r}"
        )
        try:
            result = refresh_func(spreadsheet_id)
            if isinstance(result, asyncio.Task):
                try:
                    await result
                except asyncio.CancelledError:
                    current_task = asyncio.current_task()
                    if current_task and current_task.cancelling():
                        raise
                    logger.info(
                        "refresh-date-dependent step superseded "
                        f"spreadsheet_id={spreadsheet_id} sheet={sheet_name!r}"
                    )
            else:
                await result
            step_elapsed_ms = round((asyncio.get_running_loop().time() - step_started_at) * 1000)
            logger.info(
                "refresh-date-dependent step complete "
                f"spreadsheet_id={spreadsheet_id} "
                f"step={step_index}/{len(refresh_steps)} "
                f"sheet={sheet_name!r} "
                f"elapsed_ms={step_elapsed_ms}"
            )
        except Exception:
            step_elapsed_ms = round((asyncio.get_running_loop().time() - step_started_at) * 1000)
            logger.exception(
                "refresh-date-dependent step failed "
                f"spreadsheet_id={spreadsheet_id} "
                f"step={step_index}/{len(refresh_steps)} "
                f"sheet={sheet_name!r} "
                f"elapsed_ms={step_elapsed_ms}"
            )
    total_elapsed_ms = round((asyncio.get_running_loop().time() - total_started_at) * 1000)
    start_rnp_cluster_refresh_task(
        spreadsheet_id,
        force_full=True,
        builder=builder,
        sheet_ids=sheet_ids,
        date_from=date_from,
        date_to=date_to,
        log_context="date-dependent-background",
    )
    logger.info(
        "refresh-date-dependent background step queued "
        f"spreadsheet_id={spreadsheet_id} sheet='РНП по склейке'"
    )
    logger.info(
        "refresh-date-dependent sequence complete "
        f"spreadsheet_id={spreadsheet_id} "
        f"steps={len(refresh_steps)} "
        f"elapsed_ms={total_elapsed_ms}"
    )


async def run_supply_plan_refresh_in_background(body: RefreshSupplyPlanRequest) -> None:
    try:
        await refresh_supply_plan_sheet_for_spreadsheet(body.spreadsheet_id)
        logger.info(
            "refresh-supply-plan background complete "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    except asyncio.CancelledError:
        logger.info(
            "refresh-supply-plan background cancelled "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
        raise
    except Exception:
        logger.exception(
            "refresh-supply-plan background failed "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    finally:
        current_task = asyncio.current_task()
        if _SUPPLY_PLAN_REFRESH_TASKS.get(body.spreadsheet_id) is current_task:
            _SUPPLY_PLAN_REFRESH_TASKS.pop(body.spreadsheet_id, None)


async def run_date_dependent_refresh_in_background(body: RefreshDateDependentRequest) -> None:
    try:
        await refresh_date_dependent_sheets_for_spreadsheet(body.spreadsheet_id)
        logger.info(
            "refresh-date-dependent background complete "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    except asyncio.CancelledError:
        logger.info(
            "refresh-date-dependent background cancelled "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
        raise
    except Exception:
        logger.exception(
            "refresh-date-dependent background failed "
            f"spreadsheet_id={body.spreadsheet_id}"
        )
    finally:
        current_task = asyncio.current_task()
        if _DATE_DEPENDENT_REFRESH_TASKS.get(body.spreadsheet_id) is current_task:
            _DATE_DEPENDENT_REFRESH_TASKS.pop(body.spreadsheet_id, None)


@router.post(
    "/refresh-abc-analysis",
    response_model=RefreshAbcAnalysisResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'ABC Анализ' for the currently selected periods",
)
async def refresh_abc_analysis(body: RefreshAbcAnalysisRequest) -> RefreshAbcAnalysisResponse:
    refresh_scope = body.refresh_scope or "all"
    logger.info(
        f"refresh-abc-analysis request for spreadsheet_id={body.spreadsheet_id}, "
        f"refresh_scope={refresh_scope}"
    )
    await refresh_abc_analysis_sheet_for_spreadsheet(body.spreadsheet_id, refresh_scope=refresh_scope)
    return RefreshAbcAnalysisResponse(
        refreshed=False,
        message="ABC Анализ is disabled in the shortened template",
    )


@router.post(
    "/refresh-heatmap",
    response_model=RefreshHeatmapResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'Тепловая карта' for the current selectors",
)
async def refresh_heatmap(body: RefreshHeatmapRequest) -> RefreshHeatmapResponse:
    logger.info(f"refresh-heatmap request for spreadsheet_id={body.spreadsheet_id}")
    await refresh_heatmap_sheet_for_spreadsheet(body.spreadsheet_id)
    return RefreshHeatmapResponse(
        refreshed=False,
        message="Тепловая карта is disabled in the shortened template",
    )


@router.post(
    "/refresh-planning",
    response_model=RefreshPlanningResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'Планирование' for the current year/month selector",
)
async def refresh_planning(body: RefreshPlanningRequest) -> RefreshPlanningResponse:
    logger.info(f"refresh-planning request for spreadsheet_id={body.spreadsheet_id}")
    _schedule_latest_refresh(
        body.spreadsheet_id,
        label="refresh-planning",
        refresh_factory=partial(
            run_planning_refresh_in_background,
            body.spreadsheet_id,
        ),
        tasks=_PLANNING_REFRESH_TASKS,
        pending=_PLANNING_REFRESH_PENDING,
    )
    return RefreshPlanningResponse(
        refreshed=True,
        message="Планирование latest refresh accepted",
    )


@router.post(
    "/refresh-plan-fact",
    response_model=RefreshPlanFactResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'План/Факт' for the current year/month selector",
)
async def refresh_plan_fact(body: RefreshPlanFactRequest) -> RefreshPlanFactResponse:
    logger.info(f"refresh-plan-fact request for spreadsheet_id={body.spreadsheet_id}")
    _schedule_latest_refresh(
        body.spreadsheet_id,
        label="refresh-plan-fact",
        refresh_factory=partial(
            run_plan_fact_refresh_in_background,
            body.spreadsheet_id,
        ),
        tasks=_PLAN_FACT_REFRESH_TASKS,
        pending=_PLAN_FACT_REFRESH_PENDING,
    )
    return RefreshPlanFactResponse(
        refreshed=True,
        message="План/Факт latest refresh accepted",
    )


@router.post(
    "/refresh-supply-plan",
    response_model=RefreshSupplyPlanResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'План поставок' for the current selected period",
)
async def refresh_supply_plan(body: RefreshSupplyPlanRequest) -> RefreshSupplyPlanResponse:
    logger.info(f"refresh-supply-plan request for spreadsheet_id={body.spreadsheet_id}")
    previous_task = _SUPPLY_PLAN_REFRESH_TASKS.get(body.spreadsheet_id)
    if previous_task and not previous_task.done():
        return RefreshSupplyPlanResponse(
            refreshed=True,
            message="План поставок refresh already running",
        )

    _SUPPLY_PLAN_REFRESH_TASKS[body.spreadsheet_id] = asyncio.create_task(
        run_supply_plan_refresh_in_background(body)
    )
    return RefreshSupplyPlanResponse(
        refreshed=True,
        message="План поставок refresh accepted",
    )


@router.post(
    "/refresh-date-dependent",
    response_model=RefreshDateDependentResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Refresh sheets that use the global 'Дата' period selector",
)
async def refresh_date_dependent(body: RefreshDateDependentRequest) -> RefreshDateDependentResponse:
    logger.info(f"refresh-date-dependent request for spreadsheet_id={body.spreadsheet_id}")
    previous_task = _DATE_DEPENDENT_REFRESH_TASKS.get(body.spreadsheet_id)
    if previous_task and not previous_task.done():
        return RefreshDateDependentResponse(
            refreshed=True,
            message="Дата-dependent refresh already running",
        )
    cluster_task = _RNP_CLUSTER_REFRESH_TASKS.get(body.spreadsheet_id)
    if cluster_task and not cluster_task.done():
        return RefreshDateDependentResponse(
            refreshed=True,
            message="Дата-dependent refresh deferred while cluster refresh is running",
        )

    _DATE_DEPENDENT_REFRESH_TASKS[body.spreadsheet_id] = asyncio.create_task(
        run_date_dependent_refresh_in_background(body)
    )
    return RefreshDateDependentResponse(
        refreshed=True,
        message="Дата-dependent refresh accepted",
    )


@router.post(
    "/refresh-dds",
    response_model=RefreshDdsResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'ДДС' row 5 for the year selected in B1",
)
async def refresh_dds(body: RefreshDdsRequest) -> RefreshDdsResponse:
    logger.info(
        f"refresh-dds request for spreadsheet_id={body.spreadsheet_id} year={body.year}"
    )
    await refresh_dds_sheet_for_spreadsheet(body.spreadsheet_id, year=body.year)
    return RefreshDdsResponse(
        refreshed=False,
        message="ДДС is disabled in the shortened template",
    )


@router.post(
    "/refresh-rnp-store",
    response_model=RefreshRnpStoreResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'РНП по кабинету' for the currently selected start date",
)
async def refresh_rnp_store(body: RefreshRnpStoreRequest) -> RefreshRnpStoreResponse:
    logger.info(f"refresh-rnp-store request for spreadsheet_id={body.spreadsheet_id}")
    previous_task = _RNP_STORE_REFRESH_TASKS.get(body.spreadsheet_id)
    if previous_task and not previous_task.done():
        return RefreshRnpStoreResponse(
            refreshed=True,
            message="РНП по кабинету refresh already running",
        )

    _RNP_STORE_REFRESH_TASKS[body.spreadsheet_id] = asyncio.create_task(
        run_rnp_store_refresh_in_background(body)
    )
    return RefreshRnpStoreResponse(
        refreshed=True,
        message="РНП по кабинету refresh accepted",
    )


@router.post(
    "/refresh-rnp-sku",
    response_model=RefreshRnpSkuResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'РНП по SKU' for the currently selected SKU",
)
async def refresh_rnp_sku(body: RefreshRnpSkuRequest) -> RefreshRnpSkuResponse:
    logger.info(f"refresh-rnp-sku request for spreadsheet_id={body.spreadsheet_id}")
    _schedule_latest_refresh(
        body.spreadsheet_id,
        label="refresh-rnp-sku",
        refresh_factory=partial(run_rnp_sku_refresh_in_background, body),
        tasks=_RNP_SKU_REFRESH_TASKS,
        pending=_RNP_SKU_REFRESH_PENDING,
    )
    return RefreshRnpSkuResponse(
        refreshed=True,
        message="РНП по SKU latest refresh accepted",
    )


@router.post(
    "/refresh-rnp-cluster",
    response_model=RefreshRnpClusterResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Rebuild 'РНП по склейке' for the currently selected cluster",
)
async def refresh_rnp_cluster(body: RefreshRnpClusterRequest) -> RefreshRnpClusterResponse:
    logger.info(f"refresh-rnp-cluster request for spreadsheet_id={body.spreadsheet_id}")
    start_rnp_cluster_refresh_task(
        body.spreadsheet_id,
        date_from=body.date_from,
        date_to=body.date_to,
        force_full=body.force_full,
        log_context="endpoint",
    )
    return RefreshRnpClusterResponse(
        refreshed=True,
        message="РНП по склейке latest refresh accepted",
    )


# ── Cost-history endpoint ─────────────────────────────────────────────────────


class SaveCostHistoryEntry(BaseModel):
    nm_id: int
    effective_date: date
    cost: float


class SaveCostHistoryRequest(BaseModel):
    spreadsheet_id: str
    telegram_id: int | None = None
    entries: list[SaveCostHistoryEntry] = Field(default_factory=list)
    replace_per_nm: bool = False
    replace_nm_id: int | None = None


class SaveCostHistoryResponse(BaseModel):
    saved: bool
    accepted: int
    message: str


@router.post(
    "/save-cost-history",
    response_model=SaveCostHistoryResponse,
    dependencies=[Depends(verify_sheet_api_key)],
    summary="Upsert nm_id × effective_date × cost rows from Apps Script onEdit",
)
async def save_cost_history(body: SaveCostHistoryRequest) -> SaveCostHistoryResponse:
    """
    Persist cost-history rows triggered by edits on 'Мои товары'.

    Two modes are supported:
      1. Q:R append mode — upsert only the new (nm_id, effective_date, cost).
      2. S:... history-fix mode — replace the whole history for one nm_id so
         that manual corrections on the sheet overwrite stale DB rows too.

    Rebuilds of metric sheets (РНП по кабинету, РНП по SKU, РНП по склейке,
    ABC, ОПиУ) are NOT triggered here — they pick up the new history on the
    next manual or nightly rebuild.
    """
    from services.storage.nm_cost_history_db import NmCostHistoryService

    if not body.entries and not (body.replace_per_nm and body.replace_nm_id):
        return SaveCostHistoryResponse(saved=True, accepted=0, message="no entries")

    service = NmCostHistoryService()
    payload = [
        (entry.nm_id, entry.effective_date, entry.cost)
        for entry in body.entries
    ]

    if body.replace_per_nm:
        accepted = 0
        if body.replace_nm_id is not None:
            accepted = await service.replace_for_nm(
                spreadsheet_id=body.spreadsheet_id,
                nm_id=body.replace_nm_id,
                entries=payload,
                telegram_id=body.telegram_id,
            )
            logger.info(
                "save-cost-history: replaced %s entries for spreadsheet_id=%s nm_id=%s",
                accepted,
                body.spreadsheet_id,
                body.replace_nm_id,
            )
        else:
            grouped_payload: dict[int, list[tuple[int, date, float]]] = {}
            for nm_id, effective_date, cost in payload:
                grouped_payload.setdefault(int(nm_id), []).append((nm_id, effective_date, cost))
            for nm_id, nm_entries in grouped_payload.items():
                accepted += await service.replace_for_nm(
                    spreadsheet_id=body.spreadsheet_id,
                    nm_id=nm_id,
                    entries=nm_entries,
                    telegram_id=body.telegram_id,
                )
            logger.info(
                "save-cost-history: replaced %s entries across %s nm_ids for spreadsheet_id=%s",
                accepted,
                len(grouped_payload),
                body.spreadsheet_id,
            )
    else:
        accepted = await service.upsert_many(
            spreadsheet_id=body.spreadsheet_id,
            entries=payload,
            telegram_id=body.telegram_id,
        )
        logger.info(
            f"save-cost-history: upserted {accepted} entries for "
            f"spreadsheet_id={body.spreadsheet_id}"
        )

    return SaveCostHistoryResponse(
        saved=True,
        accepted=accepted,
        message=(
            f"{accepted} entries replaced"
            if body.replace_per_nm
            else f"{accepted} entries upserted"
        ),
    )

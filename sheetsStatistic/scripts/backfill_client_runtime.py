from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loguru import logger
from sqlalchemy import text

from config import settings
from database.models import (
    ClientPayment,
    ClientSpreadsheet,
    ClientSubscription,
    PaymentProvider,
    PaymentState,
    SecretType,
    SubscriptionState,
)
from database.session import get_session
from scripts._apply_unit_dropdowns import main as apply_unit_dropdowns
from services.runtime_state import ClientRuntimeService
from services.storage.finance_db import FinanceDbService
from services.storage.finance_detailed_sync import sync_finance_detailed_period_to_db
from services.wildberries.client import WBRetryLaterError
from services.wildberries.finance import FinanceDetailedService
from services.wildberries.rate_limits import FinanceBasicPolicy, FinanceRateLimitBlocked
from utils.encryption import decrypt_key


def _display_name(first_name: str | None, last_name: str | None, username: str | None, telegram_id: int) -> str:
    return " ".join(part for part in [first_name, last_name] if part).strip() or username or str(telegram_id)


async def _onboard_finance_for_client(
    spreadsheet_id: str,
    wb_api_key: str,
    telegram_id: int | None = None,
) -> int:
    """Pull up to 31 days of finance detailed data for a newly onboarded client.

    Respects the Basic rate policy: if the quota is exhausted mid-pagination,
    the worker persists the current rrdId cursor and logs the stop so the
    nightly scheduler (or next backfill tick) can resume later.

    Returns the number of rows written to the database.
    """
    db = FinanceDbService()
    await db.ensure_tables()

    # Determine the 31-day window ending yesterday (Moscow time)
    msk_now = datetime.now(timezone(timedelta(hours=3)))
    date_to = (msk_now - timedelta(days=1)).date()
    date_from = date_to - timedelta(days=30)  # 31 days inclusive

    # Check if there's a pending pagination cursor from a previous attempt
    pending_cursor = await db.last_pending_cursor(spreadsheet_id)
    start_rrd_id = pending_cursor or 0

    # Check shared rate-limit state for this spreadsheet before any API call.
    now_utc = datetime.now(timezone.utc)
    recent_calls = await db.recent_call_times(
        spreadsheet_id,
        since=now_utc - timedelta(hours=24),
    )
    last_success = await db.last_success_at(spreadsheet_id)
    last_retry_after_seconds, last_retry_after_at = await db.last_retry_after(spreadsheet_id)

    policy = FinanceBasicPolicy()
    service = FinanceDetailedService(
        api_key=wb_api_key,
        rate_policy=policy,
        max_retry_wait_seconds=0,
        single_page_mode=True,
    )

    request_kind = "pagination" if start_rrd_id > 0 else "initial"
    log_id = await db.log_start(
        spreadsheet_id,
        request_kind=request_kind,
        date_from=date_from,
        date_to=date_to,
        rrd_id_from=start_rrd_id,
        telegram_id=telegram_id,
    )

    try:
        result = await service.fetch(
            date_from=date_from,
            date_to=date_to,
            start_rrd_id=start_rrd_id,
            rate_limit_last_success_at=last_success,
            rate_limit_recent_calls=recent_calls,
            rate_limit_last_retry_after_seconds=last_retry_after_seconds,
            rate_limit_last_retry_after_at=last_retry_after_at,
        )
    except FinanceRateLimitBlocked as exc:
        logger.warning(
            f"finance_onboard: rate-limited for {spreadsheet_id}, "
            f"will resume after {exc.wait_until.isoformat()}"
        )
        await db.log_complete(
            log_id,
            status="rate_limited",
            error_message=exc.reason,
        )
        return 0
    except WBRetryLaterError as exc:
        logger.warning(
            f"finance_onboard: WB retry-after for {spreadsheet_id}: {exc}"
        )
        await db.log_complete(
            log_id,
            status="retry_after",
            http_status=exc.status,
            retry_after_seconds=exc.retry_after_seconds,
            error_message=str(exc),
        )
        return 0
    except Exception as exc:
        logger.error(f"finance_onboard: unexpected error for {spreadsheet_id}: {exc}")
        await db.log_complete(
            log_id,
            status="failed",
            error_message=str(exc)[:2000],
        )
        return 0

    # Persist fetched rows
    rows_written = 0
    if result.rows:
        rows_written = await db.replace_period(
            spreadsheet_id=spreadsheet_id,
            date_from=date_from,
            date_to=date_to,
            rows=result.rows,
            telegram_id=telegram_id,
            replace_existing=start_rrd_id <= 0,
        )

    # Log completion
    if result.completed:
        await db.log_complete(
            log_id,
            status="ok",
            rrd_id_to=result.last_rrd_id,
            pages=result.pages,
            rows_written=rows_written,
        )
        logger.info(
            f"finance_onboard: completed for {spreadsheet_id}, "
            f"{rows_written} rows written, {result.pages} pages"
        )
    else:
        status = "pagination_stopped"
        retry_after_seconds = None
        stopped_reason = str(result.stopped_reason or "")
        if stopped_reason.startswith("retry-after:"):
            status = "retry_after"
            try:
                retry_after_seconds = max(
                    float(stopped_reason.split(":", 1)[1].rstrip("s")),
                    policy.min_interval.total_seconds(),
                )
            except (TypeError, ValueError):
                retry_after_seconds = policy.min_interval.total_seconds()
        # Pagination stopped — persist cursor for resumption
        await db.log_complete(
            log_id,
            status=status,
            rrd_id_to=result.last_rrd_id,
            pages=result.pages,
            rows_written=rows_written,
            retry_after_seconds=retry_after_seconds,
            error_message=stopped_reason[:2000] or None,
        )
        logger.info(
            f"finance_onboard: pagination stopped for {spreadsheet_id} at rrdId={result.last_rrd_id}, "
            f"{rows_written} rows written so far, reason={result.stopped_reason}"
        )

    return rows_written


async def main() -> None:
    runtime = ClientRuntimeService()

    async with get_session() as session:
        await runtime.ensure_worker(session)

        users = (
            await session.execute(
                text(
                    """
                    select
                        u.telegram_id,
                        u.username,
                        u.first_name,
                        u.last_name,
                        u.wb_api_key_encrypted as user_key,
                        u.sheet_url as user_sheet_url,
                        us.spreadsheet_id,
                        us.spreadsheet_url,
                        us.wb_api_key_encrypted as sheet_key,
                        us.is_active as sheet_is_active
                    from users u
                    left join user_sheets us on us.telegram_id = u.telegram_id
                    order by u.telegram_id
                    """
                )
            )
        ).mappings().all()

        created_clients = 0
        mirrored_keys = 0
        mirrored_sheets = 0

        for row in users:
            telegram_id = int(row["telegram_id"])
            client = await runtime.ensure_telegram_client(
                session,
                telegram_id=telegram_id,
                platform_username=row["username"],
                display_name=_display_name(
                    row["first_name"],
                    row["last_name"],
                    row["username"],
                    telegram_id,
                ),
                is_active=bool(row["sheet_is_active"]) if row["sheet_is_active"] is not None else True,
            )
            created_clients += 1

            encrypted_key = row["sheet_key"] or row["user_key"]
            if encrypted_key:
                await runtime.upsert_client_secret(
                    session,
                    client_id=client.id,
                    secret_type=SecretType.WB_API_KEY,
                    encrypted_value=encrypted_key,
                )
                mirrored_keys += 1

            spreadsheet_id = row["spreadsheet_id"]
            spreadsheet_url = row["spreadsheet_url"] or row["user_sheet_url"]
            if spreadsheet_id or spreadsheet_url:
                await runtime.upsert_client_spreadsheet(
                    session,
                    client_id=client.id,
                    spreadsheet_id=spreadsheet_id,
                    spreadsheet_url=spreadsheet_url,
                    starter_spreadsheet_id=settings.client_starter_spreadsheet_id,
                    status="ready" if spreadsheet_id else "pending",
                    apps_script_configured=bool(settings.sheets_api_base_url),
                )
                mirrored_sheets += 1

        subscriptions = (
            await session.execute(
                text(
                    """
                    select
                        s.user_id as telegram_id,
                        s.status,
                        s.started_at,
                        s.expires_at,
                        s.yookassa_payment_id,
                        s.yookassa_payment_method_id
                    from subscriptions s
                    order by s.id
                    """
                )
            )
        ).mappings().all()

        subscription_rows = 0
        for row in subscriptions:
            client = await runtime.get_client_by_telegram(session, int(row["telegram_id"]))
            if client is None:
                continue

            exists = (
                await session.execute(
                    text(
                        """
                        select 1
                        from client_subscription
                        where client_id = :client_id
                          and started_at is not distinct from :started_at
                          and expires_at is not distinct from :expires_at
                        limit 1
                        """
                    ),
                    {
                        "client_id": client.id,
                        "started_at": row["started_at"],
                        "expires_at": row["expires_at"],
                    },
                )
            ).first()
            if exists:
                continue

            mapped_state = {
                "active": SubscriptionState.ACTIVE,
                "pending": SubscriptionState.PENDING,
                "expired": SubscriptionState.EXPIRED,
            }.get(str(row["status"]), SubscriptionState.PENDING)

            session.add(
                ClientSubscription(
                    client_id=client.id,
                    plan_code="base",
                    state=mapped_state,
                    auto_renew=True,
                    started_at=row["started_at"],
                    expires_at=row["expires_at"],
                    payment_provider=PaymentProvider.YOOKASSA,
                    provider_subscription_id=row["yookassa_payment_id"],
                    provider_payment_method_id=row["yookassa_payment_method_id"],
                )
            )
            subscription_rows += 1

        payments = (
            await session.execute(
                text(
                    """
                    select
                        p.user_id as telegram_id,
                        p.yookassa_payment_id,
                        p.yookassa_payment_method_id,
                        p.amount_rub,
                        p.status,
                        p.created_at,
                        p.updated_at
                    from payments p
                    order by p.id
                    """
                )
            )
        ).mappings().all()

        payment_rows = 0
        for row in payments:
            client = await runtime.get_client_by_telegram(session, int(row["telegram_id"]))
            if client is None:
                continue

            exists = (
                await session.execute(
                    text(
                        """
                        select 1
                        from client_payment
                        where payment_provider = 'yookassa'
                          and provider_payment_id = :provider_payment_id
                        limit 1
                        """
                    ),
                    {"provider_payment_id": row["yookassa_payment_id"]},
                )
            ).first()
            if exists:
                continue

            mapped_state = {
                "pending": PaymentState.PENDING,
                "succeeded": PaymentState.SUCCEEDED,
                "canceled": PaymentState.CANCELED,
                "refunded": PaymentState.REFUNDED,
            }.get(str(row["status"]), PaymentState.PENDING)

            session.add(
                ClientPayment(
                    client_id=client.id,
                    payment_provider=PaymentProvider.YOOKASSA,
                    provider_payment_id=row["yookassa_payment_id"],
                    provider_payment_method_id=row["yookassa_payment_method_id"],
                    amount_rub=int(row["amount_rub"] or 0),
                    status=mapped_state,
                    paid_at=row["updated_at"] if mapped_state == PaymentState.SUCCEEDED else None,
                    raw_payload=None,
                )
            )
            payment_rows += 1

        print(
            {
                "clients_seen": len(users),
                "client_rows_touched": created_clients,
                "keys_mirrored": mirrored_keys,
                "spreadsheets_mirrored": mirrored_sheets,
                "subscriptions_inserted": subscription_rows,
                "payments_inserted": payment_rows,
            }
        )

    # ── Finance onboarding: pull last 31 days for each active client ──────────
    logger.info("Starting finance detailed onboarding for active clients...")
    finance_results: list[dict] = []

    async with get_session() as session:
        active_sheets = (
            await session.execute(
                text(
                    """
                    select
                        us.spreadsheet_id,
                        us.telegram_id,
                        us.wb_api_key_encrypted
                    from user_sheets us
                    where us.is_active = true
                      and us.spreadsheet_id is not null
                      and us.wb_api_key_encrypted is not null
                    order by us.telegram_id
                    """
                )
            )
        ).mappings().all()

    for sheet_row in active_sheets:
        spreadsheet_id = sheet_row["spreadsheet_id"]
        telegram_id = int(sheet_row["telegram_id"])
        encrypted_key = sheet_row["wb_api_key_encrypted"]

        try:
            wb_api_key = decrypt_key(encrypted_key)
        except (ValueError, Exception) as exc:
            logger.warning(
                f"finance_onboard: cannot decrypt key for telegram_id={telegram_id}: {exc}"
            )
            continue

        rows_written = await _onboard_finance_for_client(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            telegram_id=telegram_id,
        )
        finance_results.append({
            "telegram_id": telegram_id,
            "spreadsheet_id": spreadsheet_id,
            "rows_written": rows_written,
        })

    total_finance_rows = sum(r["rows_written"] for r in finance_results)
    clients_with_data = sum(1 for r in finance_results if r["rows_written"] > 0)
    logger.info(
        f"Finance onboarding complete: {clients_with_data}/{len(finance_results)} clients "
        f"received data, {total_finance_rows} total rows written"
    )
    print(
        {
            "finance_clients_processed": len(finance_results),
            "finance_clients_with_data": clients_with_data,
            "finance_total_rows_written": total_finance_rows,
        }
    )

    # ── UNIT-экономика onboarding ────────────────────────────────────────────
    # The 'Тарифы и комиссии WB' tab gets refreshed nightly and the
    # UNIT-экономика formulas anchor onto it. For brand-new clients we
    # apply the formulas / dropdowns / fills right after the tariff sheet
    # is populated so the calculator works immediately, without waiting
    # for the next nightly run.
    logger.info("Starting UNIT-экономика onboarding for active clients...")
    unit_ok = 0
    unit_fail = 0
    unit_skip = 0
    async with get_session() as session:
        result = await session.execute(
            text(
                """
                select us.spreadsheet_id
                from user_sheet us
                where us.is_active is true
                  and us.spreadsheet_id is not null
                """
            )
        )
        unit_targets: list[str] = [row[0] for row in result.all() if row[0]]
    test_sid = (settings.wb_test_spreadsheet_id or "").strip()
    if test_sid and test_sid not in unit_targets:
        unit_targets.append(test_sid)

    for sid in unit_targets:
        try:
            await apply_unit_dropdowns(sid)
            unit_ok += 1
        except RuntimeError as exc:
            # Most common case: tariff tab not populated yet for this
            # spreadsheet (nightly hasn't run, or the tab was deleted).
            unit_skip += 1
            logger.info(f"unit_onboard: skipped {sid}: {exc}")
        except Exception as exc:
            unit_fail += 1
            logger.warning(f"unit_onboard: failed for {sid}: {exc}")
    logger.info(
        f"UNIT-экономика onboarding complete: ok={unit_ok}, "
        f"skipped={unit_skip}, failed={unit_fail}, total={len(unit_targets)}"
    )
    print(
        {
            "unit_clients_processed": len(unit_targets),
            "unit_clients_ok": unit_ok,
            "unit_clients_skipped": unit_skip,
            "unit_clients_failed": unit_fail,
        }
    )


if __name__ == "__main__":
    asyncio.run(main())

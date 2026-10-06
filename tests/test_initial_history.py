"""Initial 90-day onboarding against disposable PG; no WB/Sheets/Telegram traffic."""
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

import test_cabinet_flow as fixture
from api.endpoints import sheets
from database.models import (
    CabinetNotification, ClientAccount, ClientPlatform, ClientStatus,
    ClientSubscription, SubscriptionState, SyncJobStatus, UserSheet,
)
from services import backfill_coordinator as coordinator
from services.initial_load import latest_initial_job
from services.wildberries.client import WBRetryLaterError


@unittest.skipUnless(os.getenv("CABINET_TEST_DB_URL"), "Use disposable local PG")
class InitialHistoryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.CabinetFlowTests.asyncSetUp
    asyncTearDown = fixture.CabinetFlowTests.asyncTearDown
    create = fixture.CabinetFlowTests.create

    async def context(self):
        created = await self.create()
        client_id, sid, key = await coordinator._load_client_state(created.cabinet_id)
        async with self.session() as db:
            job = await latest_initial_job(db, client_id)
        return created, client_id, sid, key, job.target_date_from, job.target_date_to

    async def seed_progress(self, client_id, stream, start, end, *, done=False):
        await coordinator._set_progress(
            client_id=client_id, stream_key=stream, cursor_date=start,
            checkpoint_json={"status": "done" if done else "queued", "initial_history": True,
                             "target_date_from": start.isoformat(), "target_date_to": end.isoformat()},
        )

    async def test_free_onboarding_uses_first_key_moscow_day_and_90_dates(self):
        self.now = datetime(2026, 9, 10, 22, tzinfo=timezone.utc)
        created, client_id, sid, _, start, end = await self.context()
        self.assertEqual(end, date(2026, 9, 10))
        self.assertEqual(start, date(2026, 6, 13))
        self.assertEqual((end - start).days + 1, 90)
        self.drive.prepare_client_copy.assert_awaited_once_with(sid, analytics_start_date=start)
        self.now += timedelta(days=3)
        await self.create(cabinet_id=created.cabinet_id, key="rotated")
        self.assertEqual(await coordinator._initial_period(client_id), (start, end))

    async def test_paid_onboarding_anchors_to_subscription_not_delayed_key(self):
        purchased = self.now - timedelta(days=5)
        async with self.session() as db:
            owner = ClientAccount(platform=ClientPlatform.TELEGRAM, platform_user_id="101",
                                  legacy_telegram_id=101, display_name="Owner")
            db.add(owner)
            await db.flush()
            db.add(ClientSubscription(client_id=owner.id, state=SubscriptionState.ACTIVE,
                                      started_at=purchased, expires_at=purchased + timedelta(days=30)))
        _, _, _, _, start, end = await self.context()
        self.assertEqual(end, date(2026, 9, 5))
        self.assertEqual((end - start).days + 1, 90)

    async def test_tick_initializes_all_streams_with_fixed_dates_without_midnight_catchup(self):
        created, client_id, _, _, start, end = await self.context()
        processor = AsyncMock(return_value=False)
        specs = tuple(coordinator._StreamSpec(k, 1, processor) for k in coordinator._required_streams())
        with patch.object(coordinator, "_stream_specs", return_value=specs), \
                patch.object(coordinator, "_stream_spec_for", side_effect=lambda key, token: next(s for s in specs if s.key == key)), \
                patch.object(coordinator, "_queue_initial_funnel_catchup", AsyncMock()) as catchup, \
                patch.object(coordinator, "_schedule_rebuild"):
            await coordinator._run_client_backfill_tick_locked(created.cabinet_id)
            catchup.assert_not_awaited()
        for spec in specs:
            progress = await coordinator._get_progress(client_id, spec.key)
            self.assertEqual(progress.checkpoint_json["target_date_from"], start.isoformat())
            self.assertEqual(progress.checkpoint_json["target_date_to"], end.isoformat())
            self.assertTrue(progress.checkpoint_json["initial_history"])
        for call in processor.await_args_list:
            self.assertEqual(call.args[-2:], (start, end))

    async def test_finance_drains_each_window_and_resumes_exact_page_after_429(self):
        _, client_id, sid, key, start, end = await self.context()
        stream = coordinator.STREAM_FINANCE_DETAILED
        await self.seed_progress(client_id, stream, start, end)
        full = SimpleNamespace(rows_written=100000, completed=False, last_rrd_id=9876543210, stopped_reason="single-page")
        empty = SimpleNamespace(rows_written=0, completed=True, last_rrd_id=9876543210, stopped_reason=None)
        limited = WBRetryLaterError(method="GET", path="finance", status=429,
                                   retry_after_seconds=120, url="test")
        sync = AsyncMock(side_effect=[full, limited, empty, full, empty, full, empty])
        with patch.object(coordinator, "sync_finance_detailed_period_to_db", sync):
            for i in range(7):
                await coordinator._process_finance_detailed(client_id, stream, sid, key, start, end)
                state = await coordinator._get_progress(client_id, stream)
                self.assertEqual(coordinator._progress_done(state), i == 6)
                if i == 1:
                    self.assertEqual(state.cursor_text, "9876543210")
                    self.assertEqual(state.checkpoint_json["finance_date_from"], start.isoformat())
                    self.assertTrue(state.checkpoint_json["initial_history"])
        calls = [c.kwargs for c in sync.await_args_list]
        self.assertEqual([c["start_rrd_id"] for c in calls], [0, 9876543210, 9876543210, 0, 9876543210, 0, 9876543210])
        windows = [(calls[i]["date_from"], calls[i]["date_to"]) for i in (0, 3, 5)]
        self.assertEqual(windows, [(start, start + timedelta(days=30)),
                                  (start + timedelta(days=31), start + timedelta(days=61)),
                                  (start + timedelta(days=62), end)])
        self.assertTrue(all(c["single_page"] and c["replace_existing"] is False for c in calls))

    async def test_ads_90_days_split_31_31_28_and_retry_keeps_window(self):
        _, client_id, sid, key, start, end = await self.context()
        stream = coordinator.STREAM_ADS
        await self.seed_progress(client_id, stream, start, end)
        limited = WBRetryLaterError(method="GET", path="ads", status=429, retry_after_seconds=80, url="test")
        sync = AsyncMock(side_effect=[None, limited, None, None])
        with patch.object(coordinator, "sync_ad_campaigns_period_to_db", sync):
            for i in range(4):
                await coordinator._process_ads(client_id, stream, sid, key, start, end)
                state = await coordinator._get_progress(client_id, stream)
                self.assertEqual(coordinator._progress_done(state), i == 3)
        calls = [c.kwargs for c in sync.await_args_list]
        self.assertEqual(calls[1], calls[2])
        self.assertEqual([(calls[i]["date_to"] - calls[i]["date_from"]).days + 1 for i in (0, 2, 3)], [31, 31, 28])
        self.assertEqual(calls[-1]["date_to"], end)

    async def test_link_only_after_all_streams_and_successful_full_workbook(self):
        created, client_id, sid, key, start, end = await self.context()
        specs = coordinator._required_streams()
        build = AsyncMock()
        with patch.object(coordinator, "MasterSheetBuilder", return_value=SimpleNamespace(build=build)), \
                patch.object(coordinator, "_utc_now", return_value=self.now):
            for stream in specs[:-1]:
                await self.seed_progress(client_id, stream, start, end, done=True)
            await coordinator._finish_client_if_complete(client_id, sid, key)
            build.assert_not_awaited()
            await self.seed_progress(client_id, specs[-1], start, end, done=True)
            build.side_effect = RuntimeError("Sheets temporarily unavailable")
            await coordinator._finish_client_if_complete(client_id, sid, key)
            self.assertFalse((await sheets.get_sheet_status(101, created.cabinet_id)).share_ready)
            async with self.session() as db:
                self.assertEqual(list(await db.scalars(select(CabinetNotification))), [])
                self.assertEqual((await db.get(ClientAccount, client_id)).status, ClientStatus.BACKFILLING)
            # Even force rebuild observes the retry delay after a Google error.
            await coordinator._finish_client_if_complete(client_id, sid, key)
            self.assertEqual(build.await_count, 1)
            state = await coordinator._get_progress(client_id, coordinator.STREAM_REBUILD_STATE)
            await coordinator._set_progress(client_id=client_id, stream_key=coordinator.STREAM_REBUILD_STATE,
                cursor_date=None, checkpoint_json={**state.checkpoint_json, "next_allowed_at": 0})
            build.side_effect = None
            await coordinator._finish_client_if_complete(client_id, sid, key)
            await coordinator._finish_client_if_complete(client_id, sid, key)
            self.assertEqual(build.await_count, 2)
            build.assert_awaited_with(wb_api_key=key, spreadsheet_id=sid,
                                     date_from_override=start, date_to_override=end, complete_initial=True)
        status = await sheets.get_sheet_status(101, created.cabinet_id)
        self.assertTrue(status.share_ready)
        self.assertTrue(status.sheet_url)
        async with self.session() as db:
            notes = list(await db.scalars(select(CabinetNotification)))
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0].due_at, self.now)
            self.assertEqual((await latest_initial_job(db, client_id)).status, SyncJobStatus.COMPLETED)
            self.assertEqual((await db.get(UserSheet, created.cabinet_id)).link_available_at, self.now)

    async def test_done_for_wrong_period_cannot_publish(self):
        _, client_id, sid, key, start, end = await self.context()
        for stream in coordinator._required_streams():
            await self.seed_progress(client_id, stream, start + timedelta(days=60), end, done=True)
        with patch.object(coordinator, "_maybe_rebuild_after_backfill", AsyncMock()) as build:
            await coordinator._finish_client_if_complete(client_id, sid, key)
            build.assert_not_awaited()

    async def test_legacy_timer_cannot_expose_url_while_initial_job_is_running(self):
        created, client_id, _, _, _, _ = await self.context()
        async with self.session() as db:
            (await db.get(UserSheet, created.cabinet_id)).link_available_at = self.now - timedelta(hours=8)
            (await latest_initial_job(db, client_id)).status = SyncJobStatus.RUNNING
        status = await sheets.get_sheet_status(101, created.cabinet_id)
        self.assertFalse(status.share_ready)
        self.assertEqual(status.sheet_url, None)
        self.assertEqual((await self.create()).sheet_url, "")

    async def test_no_hourly_google_writes_for_unpublished_initial_workbook(self):
        _, client_id, sid, key, _, _ = await self.context()
        with patch.object(coordinator, "MasterSheetBuilder") as builder:
            result = await coordinator._rebuild_after_backfill_locked(client_id=client_id, spreadsheet_id=sid, wb_api_key=key)
            self.assertFalse(result)
            builder.assert_not_called()

    async def test_completed_empty_shop_does_not_start_another_initial_job(self):
        from tasks import update_job
        _, client_id, sid, _, _, _ = await self.context()
        async with self.session() as db:
            (await latest_initial_job(db, client_id)).status = SyncJobStatus.COMPLETED
        with patch.object(update_job, "get_session", self.session), \
                patch.object(update_job, "_has_any_cached_client_data", AsyncMock(return_value=False)) as cached:
            self.assertFalse(await update_job._needs_initial_fill(client_id, sid))
            cached.assert_not_awaited()

    async def test_old_pending_notification_is_due_now_after_success(self):
        created, client_id, sid, key, start, end = await self.context()
        async with self.session() as db:
            db.add(CabinetNotification(cabinet_id=created.cabinet_id, user_id=101,
                cabinet_name="Shop A", sheet_url="old", due_at=self.now + timedelta(hours=8)))
        for stream in coordinator._required_streams():
            await self.seed_progress(client_id, stream, start, end, done=True)
        with patch.object(coordinator, "_maybe_rebuild_after_backfill", AsyncMock(return_value=True)), \
                patch.object(coordinator, "_utc_now", return_value=self.now):
            await coordinator._finish_client_if_complete(client_id, sid, key)
        async with self.session() as db:
            notes = list(await db.scalars(select(CabinetNotification)))
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0].due_at, self.now)
            self.assertIn(sid, notes[0].sheet_url)


if __name__ == "__main__":
    unittest.main()

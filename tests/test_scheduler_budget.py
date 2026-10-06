"""Durable rate-limit and restart tests; WB/Google calls are never real."""
import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, func
import test_cabinet_flow as cabinet_fixture
from database.models import WBRequestBudget, ClientAccount, ClientStatus
from services import backfill_coordinator as coordinator
from services.wildberries import request_budget as budget
from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.funnel import FunnelService


def token(sid="seller", version="one", acc=1):
    payload = base64.urlsafe_b64encode(json.dumps({"sid": sid, "acc": acc}).encode()).decode().rstrip("=")
    return f"header.{payload}.{version}"


class Response:
    content_type = "application/json"
    def __init__(self, data=None, status=200, headers=None):
        self.data, self.status, self.headers = data, status, headers or {}
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        pass
    async def json(self):
        return self.data
    def raise_for_status(self):
        pass


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []
    def request(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.responses.pop(0)


@unittest.skipUnless(os.getenv("CABINET_TEST_DB_URL"), "Use disposable local PG")
class SchedulerBudgetTests(unittest.IsolatedAsyncioTestCase):
    create = cabinet_fixture.CabinetFlowTests.create

    async def asyncSetUp(self):
        await cabinet_fixture.CabinetFlowTests.asyncSetUp(self)
        p = patch.object(budget, "get_session", self.session)
        self.patches.append(p)
        p.start()
        p = patch.object(coordinator.nightly_window, "now_msk",
                         return_value=datetime(2026, 9, 11, 2, tzinfo=ZoneInfo("Europe/Moscow")))
        self.patches.append(p)
        p.start()
        coordinator._CLIENT_TICK_LOCKS.clear()
        coordinator._CLIENT_SHEET_LOCKS.clear()

    async def asyncTearDown(self):
        tasks = list(coordinator._CLIENT_REBUILD_RUNNERS.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        coordinator._CLIENT_REBUILD_RUNNERS.clear()
        await cabinet_fixture.CabinetFlowTests.asyncTearDown(self)

    def client(self, path="/adv/v3/fullstats", key=None, *responses):
        client = WBClient(key or token(), "https://advert-api.wildberries.ru", max_retry_wait_seconds=0)
        client._session = Session(*(responses or (Response([]),)))
        return client

    async def expire(self):
        async with self.session() as db:
            rows = (await db.scalars(select(WBRequestBudget))).all()
            for row in rows:
                row.next_allowed_at = await db.scalar(select(func.clock_timestamp() - timedelta(seconds=1)))

    async def test_atomic_reservation_only_one_caller_wins(self):
        waits = await asyncio.gather(*(budget.reserve("shared", 3600) for _ in range(12)))
        self.assertEqual(waits.count(0), 1)
        self.assertTrue(all(w == 0 or w > 3590 for w in waits))

    async def test_service_rollout_and_rollback_preserve_database_deadline(self):
        import time
        from pydantic import SecretStr
        from config import settings
        seller = token()
        path = "/api/analytics/v3/sales-funnel/products"
        bucket = budget.budget_key(seller, "https://seller-analytics-api.wildberries.ru", "POST", path)
        await budget.reserve(bucket, 1800)
        payload = base64.urlsafe_b64encode(json.dumps({
            "asid": "test-service", "exp": time.time() + 3600,
        }).encode()).decode().rstrip("=")
        secret = SecretStr(f"header.{payload}.fake")
        with patch.object(settings, "wb_service_limits_enabled", True), \
                patch.object(settings, "wb_service_token", secret):
            self.assertEqual(budget.interval(seller, path), 20)
            self.assertGreater(await budget.reserve(bucket, 20), 1700)
            await self.expire()
            waits = await asyncio.gather(*(budget.reserve(bucket, 20) for _ in range(5)))
            self.assertEqual(waits.count(0), 1)
            self.assertTrue(all(wait == 0 or wait > 15 for wait in waits))
        # Turning the flag off cannot clear the in-flight service reservation.
        self.assertGreater(await budget.reserve(bucket, 1800), 0)

    async def test_finance_snapshot_updates_existing_rows_and_preserves_absent(self):
        from services.storage import finance_detailed_db as storage
        db = storage.FinanceDetailedDbService()
        args = dict(spreadsheet_id="snapshot-sheet", date_from=date(2026, 9, 4),
                    date_to=date(2026, 9, 10), replace_existing=False)
        with patch.object(storage, "get_session", self.session):
            await db.replace_period(**args, rows=[
                {"rrdId": 11, "rrDate": "2026-09-05", "forPay": "10"},
                {"rrdId": 12, "rrDate": "2026-09-06", "forPay": "20"},
            ])
            await db.replace_period(**args, rows=[
                {"rrdId": 11, "rrDate": "2026-09-05", "forPay": "0"},
                {"rrdId": 13, "rrDate": "2026-09-07", "forPay": "30"},
            ])
            await db.replace_period(**args, rows=[])
            rows = await db.get_rows("snapshot-sheet", args["date_from"], args["date_to"])
        self.assertEqual({r["rrdId"]: float(r["forPay"]) for r in rows}, {11: 0, 12: 20, 13: 30})

    async def test_finance_resume_log_is_scoped_and_failed_attempt_keeps_previous_page(self):
        from services.storage import finance_db as storage
        db = storage.FinanceDbService()
        window = dict(date_from=date(2026, 9, 1), date_to=date(2026, 9, 7))
        with patch.object(storage, "get_session", self.session):
            log_id = await db.log_start("sheet", request_kind="weekly", **window)
            await db.log_complete(log_id, status="pagination_stopped", rrd_id_to=100)
            for sheet, kind, dates in [
                ("other", "weekly", window), ("sheet", "daily", window),
                ("sheet", "weekly", dict(date_from=date(2026, 9, 8), date_to=date(2026, 9, 14))),
            ]:
                log_id = await db.log_start(sheet, request_kind=kind, **dates)
                await db.log_complete(log_id, status="ok", rrd_id_to=999)
            log_id = await db.log_start("sheet", request_kind="weekly", rrd_id_from=100, **window)
            await db.log_complete(log_id, status="failed")
            self.assertEqual(await db.detailed_resume_state("sheet", period="weekly", **window), (100, False))
            log_id = await db.log_start("sheet", request_kind="weekly", rrd_id_from=100, **window)
            await db.log_complete(log_id, status="ok", rrd_id_to=100)
            self.assertEqual(await db.detailed_resume_state("sheet", period="weekly", **window), (100, True))

    async def test_incomplete_finance_snapshot_is_selected_and_not_replaced_by_nightly(self):
        created = await self.create()
        client_id = (await coordinator._load_client_state(created.cabinet_id))[0]
        async with self.session() as db:
            client = await db.get(ClientAccount, client_id)
            client.status = ClientStatus.ACTIVE
        await coordinator._set_progress(client_id=client_id, stream_key=coordinator.STREAM_FINANCE_DETAILED,
            cursor_date=date(2026, 9, 11), cursor_text=None,
            checkpoint_json={"status": "done", "possibly_incomplete": True,
                "next_allowed_at": 9999999999, "finance_date_from": "2026-09-04",
                "finance_date_to": "2026-09-10", "target_date_from": "2026-08-12",
                "target_date_to": "2026-09-10"})
        self.assertIn(created.cabinet_id, await coordinator._load_backfilling_clients())
        await coordinator.prepare_client_background_streams(client_id=client_id,
            date_from=date(2026, 8, 13), date_to=date(2026, 9, 11),
            stream_keys={coordinator.STREAM_FINANCE_DETAILED})
        progress = await coordinator._get_progress(client_id, coordinator.STREAM_FINANCE_DETAILED)
        self.assertFalse(coordinator._progress_done(progress))
        self.assertEqual(progress.checkpoint_json["finance_date_to"], "2026-09-10")
        self.assertEqual(progress.checkpoint_json["next_allowed_at"], 9999999999)
        self.assertEqual(progress.checkpoint_json["pending_target_date_to"], "2026-09-11")

    async def test_sellers_dispatch_without_waiting_for_slow_seller(self):
        release, started, fast = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def run(cabinet_id):
            if cabinet_id == 1:
                started.set()
                await release.wait()
            else:
                fast.set()

        with patch.object(coordinator, "_CLIENT_RUNNERS", {}), \
                patch.object(coordinator, "_load_backfilling_clients", AsyncMock(return_value=[1, 2])), \
                patch.object(coordinator, "run_client_backfill_tick", side_effect=run) as runner:
            try:
                await asyncio.wait_for(coordinator.run_backfill_tick(), 1)
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.wait_for(fast.wait(), 1)
                self.assertFalse(coordinator._CLIENT_RUNNERS[1].done())
                await coordinator.run_backfill_tick()
                await asyncio.sleep(0)
                self.assertEqual([c.args[0] for c in runner.call_args_list].count(1), 1)
            finally:
                release.set()
                await asyncio.gather(*coordinator._CLIENT_RUNNERS.values())

    async def test_finance_uses_cursor_not_replay_and_keeps_pause(self):
        c = self.client(None, None, Response([{"rrdId": 0}]), Response([]))
        path = "/api/finance/v1/sales-reports/detailed"
        with budget.replay_scope("finance"):
            self.assertEqual(await c.post(path, json={"rrdId": 0}), [{"rrdId": 0}])
            with self.assertRaises(WBRetryLaterError):
                await c.post(path, json={"rrdId": 0})
            await self.expire()
            self.assertEqual(await c.post(path, json={"rrdId": 0}), [])
        self.assertEqual(len(c._session.calls), 2)

    async def test_seller_and_endpoint_isolation_and_rotated_key(self):
        path = "/adv/v3/fullstats"
        a, rotated, other = self.client(), self.client(key=token(version="two")), self.client(key=token("other"))
        await a.get(path)
        with self.assertRaises(WBRetryLaterError):
            await rotated.get(path)
        self.assertEqual(len(rotated._session.calls), 0)
        await other.get(path)
        await self.client().get("/adv/v1/promotion/count")

    async def test_new_client_keeps_deadline_and_429_extends_it(self):
        c = self.client(None, None, Response(status=429, headers={"X-Ratelimit-Retry": "7200"}))
        with self.assertRaises(WBRetryLaterError):
            await c.get("/adv/v3/fullstats")
        await self.engine.dispose()
        c2 = self.client()
        with self.assertRaises(WBRetryLaterError) as error:
            await c2.get("/adv/v3/fullstats")
        self.assertGreater(error.exception.retry_after_seconds, 7190)
        self.assertFalse(c2._session.calls)

    async def test_journal_replays_pages_after_restart_without_http(self):
        path = "/adv/v3/fullstats"
        c = self.client(None, None, Response([{"id": 1}]))
        with budget.replay_scope("load-a"):
            self.assertEqual(await c.get(path, params={"ids": "1"}), [{"id": 1}])
        c2 = self.client(key=token(version="replacement"))
        with budget.replay_scope("load-a"):
            self.assertEqual(await c2.get(path, params={"ids": "1"}), [{"id": 1}])
            with self.assertRaises(WBRetryLaterError):
                await c2.get(path, params={"ids": "2"})
        self.assertFalse(c2._session.calls)
        with budget.replay_scope("nightly-new"):
            with self.assertRaises(WBRetryLaterError):
                await c2.get(path, params={"ids": "1"})

    async def test_status_is_not_replayed_and_task_ids_share_quota(self):
        c = self.client(None, None, Response({"data": {"status": "processing"}}), Response({"data": {"status": "done"}}))
        path = "/api/v1/warehouse_remains/tasks/first/status"
        with budget.replay_scope("stock"):
            await c.get(path)
            with self.assertRaises(WBRetryLaterError):
                await c.get(path.replace("first", "second"))
            await self.expire()
            self.assertEqual((await c.get(path))["data"]["status"], "done")

    async def test_funnel_pagination_resumes_without_repeating_page_one(self):
        # Exactly 1000 items requires the terminal second-page request.
        c = self.client(None, None, Response({"data": {"products": [{}] * 1000}}), Response({"data": {"products": []}}))
        service = FunnelService(token(), max_retry_wait_seconds=0)
        with patch.object(service, "_parse_item", return_value=None):
            with budget.replay_scope("funnel-pair"):
                with self.assertRaises(WBRetryLaterError):
                    await service._fetch_day_pair(c, date(2026, 9, 9), date(2026, 9, 10))
                await self.expire()
                await service._fetch_day_pair(c, date(2026, 9, 9), date(2026, 9, 10))
        self.assertEqual([call[1]["json"]["offset"] for call in c._session.calls], [0, 1000])

    async def test_seller_info_basic_day_limit_is_shared_between_tokens(self):
        a, b = self.client(), self.client(key=token(version="new"))
        await a.get("/api/v1/seller-info")
        with self.assertRaises(WBRetryLaterError) as error:
            await b.get("/api/v1/seller-info")
        self.assertGreater(error.exception.retry_after_seconds, 86390)

    async def test_nightly_preserves_unfinished_cursor_period_scope_and_pause(self):
        created = await self.create()
        async with self.session() as db:
            client_id = (await db.get(ClientAccount, (await coordinator._load_client_state(created.cabinet_id))[0])).id
        await coordinator._set_progress(client_id=client_id, stream_key=coordinator.STREAM_FUNNEL,
            cursor_date=date(2026, 9, 5), cursor_int=1000,
            checkpoint_json={"status": "queued", "next_allowed_at": 9999999999,
                             "target_date_from": "2026-08-12", "target_date_to": "2026-09-10"})
        before = await coordinator._get_progress(client_id, coordinator.STREAM_FUNNEL)
        await coordinator.prepare_client_background_streams(client_id=client_id,
            date_from=date(2026, 8, 13), date_to=date(2026, 9, 11))
        after = await coordinator._get_progress(client_id, coordinator.STREAM_FUNNEL)
        for key in ("request_scope", "target_date_from", "target_date_to", "next_allowed_at"):
            self.assertEqual(after.checkpoint_json[key], before.checkpoint_json[key])
        self.assertEqual(after.checkpoint_json["pending_target_date_to"], "2026-09-11")
        self.assertEqual(after.cursor_int, 1000)
        self.assertEqual(after.cursor_date, date(2026, 9, 5))

    async def test_checkpoint_helpers_keep_fixed_period_and_request_scope(self):
        created = await self.create()
        client_id = (await coordinator._load_client_state(created.cabinet_id))[0]
        await coordinator._set_progress(client_id=client_id, stream_key=coordinator.STREAM_FUNNEL,
            cursor_date=date(2026, 9, 10), checkpoint_json={"status": "queued", "target_date_from": "2026-08-12", "target_date_to": "2026-09-10"})
        before = await coordinator._get_progress(client_id, coordinator.STREAM_FUNNEL)
        await coordinator._mark_success(client_id, coordinator.STREAM_FUNNEL, cursor_date=date(2026, 9, 8), interval_seconds=1800, rows_written=2, done=False)
        after = await coordinator._get_progress(client_id, coordinator.STREAM_FUNNEL)
        for key in ("target_date_from", "target_date_to", "request_scope"):
            self.assertEqual(before.checkpoint_json[key], after.checkpoint_json[key])

    async def test_sibling_stream_runs_while_other_waits_or_fails(self):
        created = await self.create()
        entered, release, sibling = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def slow(*args):
            entered.set()
            await release.wait()
            raise RuntimeError("isolated failure")
        async def fast(*args):
            sibling.set()
            return False
        specs = (coordinator._StreamSpec("slow", 1, slow), coordinator._StreamSpec("fast", 1, fast))
        with patch.object(coordinator, "_stream_specs", return_value=specs), patch.object(coordinator, "_maybe_rebuild_after_backfill", AsyncMock()), patch.object(coordinator, "_finish_client_if_complete", AsyncMock()):
            # API fixture patches the entry point, so call the real locked worker.
            task = asyncio.create_task(coordinator._run_client_backfill_tick_locked(created.cabinet_id))
            await asyncio.wait_for(entered.wait(), 3)
            await asyncio.wait_for(sibling.wait(), 3)
            self.assertFalse(task.done())
            release.set()
            await task

    async def test_initial_load_blocks_both_nightly_paths(self):
        from tasks import update_job
        created = await self.create()
        with patch.object(update_job, "get_session", self.session), patch.object(update_job, "_run_update_for_user", AsyncMock()) as update, patch.object(update_job, "prepare_client_background_streams", AsyncMock()) as prepare:
            await update_job.run_update_for_user(created.cabinet_id)
            await update_job.run_data_collection_for_user(created.cabinet_id)
            update.assert_not_awaited()
            prepare.assert_not_awaited()

    async def test_advertising_two_batches_progress_independently_and_keep_completed(self):
        from services.wildberries import ad_campaigns
        c = self.client()
        calls = []
        def request(method, url, **kw):
            calls.append(url)
            if url.endswith("/count"):
                return Response({"adverts": [{"type": 9, "status": 7,
                    "advert_list": [{"advertId": i} for i in range(1, 52)]}]})
            ids = [int(i) for i in kw["params"]["ids"].split(",")]
            if url.endswith("/adverts"):
                return Response({"adverts": [{"id": i, "bid_type": "unified",
                    "nm_settings": [{"nm_id": i, "bids_kopecks": {"search": 100}}]} for i in ids]})
            return Response([{"advertId": i, "days": [{"date": "2026-09-10",
                "apps": [{"nm": [{"nmId": i, "sum": 5}]}]}]} for i in ids])
        c._session.request = request
        @asynccontextmanager
        async def client(*args, **kwargs):
            yield c
        with patch.object(ad_campaigns, "WBClient", client), budget.replay_scope("ads-month"):
            with self.assertRaises(WBRetryLaterError):
                await ad_campaigns.AdCampaignsService(token()).fetch(date(2026, 8, 12), date(2026, 9, 10))
            self.assertEqual(len(calls), 3)  # count + first details + first stats
            await self.expire()
            rows = await ad_campaigns.AdCampaignsService(token()).fetch(date(2026, 8, 12), date(2026, 9, 10))
        self.assertEqual(len(calls), 5)  # only second details/stats, no repeated count
        self.assertEqual(len(rows), 51)
        self.assertTrue(all(row.advert_type == "unified" and row.cpm == 1 for row in rows))

    async def test_completed_stream_queues_pending_nightly_period(self):
        created = await self.create()
        client_id = (await coordinator._load_client_state(created.cabinet_id))[0]
        async with self.session() as db:
            (await db.get(ClientAccount, client_id)).status = ClientStatus.ACTIVE
        async def finish(client_id, key, *args):
            await coordinator._mark_done(client_id, key)
            return True
        spec = coordinator._StreamSpec("pending-test", 1, finish)
        await coordinator._set_progress(client_id=client_id, stream_key=spec.key, cursor_date=None,
            checkpoint_json={"status": "queued", "target_date_from": "2026-08-12", "target_date_to": "2026-09-10",
                             "pending_target_date_from": "2026-08-13", "pending_target_date_to": "2026-09-11"})
        with patch.object(coordinator, "_stream_specs", return_value=(spec,)), patch.object(coordinator, "_schedule_rebuild"):
            await coordinator._run_client_backfill_tick_locked(created.cabinet_id)
        state = (await coordinator._get_progress(client_id, spec.key)).checkpoint_json
        self.assertEqual(state["target_date_to"], "2026-09-11")
        self.assertIsNone(state["pending_target_date_to"])
        self.assertNotEqual(state["status"], "done")

    async def test_rebuild_does_not_hold_collection_and_keeps_dirty_generation(self):
        created = await self.create()
        client_id = (await coordinator._load_client_state(created.cabinet_id))[0]
        async with self.session() as db:
            job = await coordinator.latest_initial_job(db, client_id)
            job.status = coordinator.SyncJobStatus.COMPLETED
            (await db.get(ClientAccount, client_id)).status = ClientStatus.ACTIVE
        key = coordinator.STREAM_REBUILD_STATE
        await coordinator._set_progress(client_id=client_id, stream_key=key, cursor_date=None,
            checkpoint_json={"dirty": True, "generation": 1})
        entered, release = asyncio.Event(), asyncio.Event()
        async def build(**kw):
            entered.set()
            await release.wait()
        from types import SimpleNamespace
        with patch.object(coordinator, "MasterSheetBuilder", return_value=SimpleNamespace(build=build)):
            coordinator._schedule_rebuild(created.cabinet_id, client_id, "sheet", token())
            await asyncio.wait_for(entered.wait(), 3)
            self.assertFalse(coordinator._CLIENT_TICK_LOCKS.get(created.cabinet_id, asyncio.Lock()).locked())
            await coordinator._set_progress(client_id=client_id, stream_key=key, cursor_date=None,
                checkpoint_json={"dirty": True, "generation": 2})
            release.set()
            await coordinator._CLIENT_REBUILD_RUNNERS[client_id]
        self.assertTrue((await coordinator._get_progress(client_id, key)).checkpoint_json["dirty"])

    async def test_migration_creates_budget_tables_and_is_repeatable(self):
        import importlib.util
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from database.models import WBRequestPage
        path = Path(__file__).resolve().parents[1] / "sheetsStatistic/alembic/versions/20260911_02_wb_request_budget.py"
        spec = importlib.util.spec_from_file_location("budget_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        async with self.engine.begin() as conn:
            await conn.run_sync(lambda sync: WBRequestPage.__table__.drop(sync))
            await conn.run_sync(lambda sync: WBRequestBudget.__table__.drop(sync))
            def upgrade(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    migration.upgrade()
                    migration.upgrade()
            await conn.run_sync(upgrade)
        self.assertEqual(await budget.reserve("migrated", 60), 0)


class LimitDocumentationTests(unittest.TestCase):
    def test_basic_limits_match_document(self):
        document = (Path(__file__).resolve().parents[1] / "wb_api_limits.txt").read_text(encoding="utf-8")
        for path, (basic, _) in budget.INTERVALS.items():
            self.assertIn(f"{path} | {basic}", document)

    def test_unknown_token_tier_is_conservative(self):
        for acc in (None, 2, 99, "unexpected"):
            self.assertEqual(budget.interval(token(acc=acc), "/adv/v3/fullstats"), 3600)


if __name__ == "__main__":
    unittest.main()

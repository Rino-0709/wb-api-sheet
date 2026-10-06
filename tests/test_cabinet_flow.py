"""Run separately from legacy test module stubs, against an isolated PG schema.

CABINET_TEST_DB_URL must point to a disposable local test database.
External WB, Drive, Telegram and scheduler calls are mocked.
"""
import asyncio
import os
import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.exc import IntegrityError

from api.endpoints import sheets
from database.models import Base, UserSheet, ClientAccount, CabinetNotification, ClientSyncProgress
from services.runtime_state import ClientRuntimeService
from utils.encryption import encrypt_key


@unittest.skipUnless(os.getenv("CABINET_TEST_DB_URL"), "Set disposable CABINET_TEST_DB_URL")
class CabinetFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = os.environ["CABINET_TEST_DB_URL"]
        if "127.0.0.1" not in url and "localhost" not in url:
            raise RuntimeError("Only a local disposable test DB is allowed")
        self.schema = "cabinet_test_" + uuid.uuid4().hex
        self.root = create_async_engine(url)
        async with self.root.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = create_async_engine(url, connect_args={"server_settings": {"search_path": self.schema}})
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

        @asynccontextmanager
        async def session():
            async with factory() as db:
                async with db.begin():
                    yield db
        self.session = session
        self.patches = []
        def replace(target, value):
            p = patch(target, value)
            self.patches.append(p)
            p.start()
        replace("api.endpoints.sheets.get_session", session)
        replace("services.backfill_coordinator.get_session", session)
        replace("services.cabinet_notifier.get_session", session)
        replace("api.endpoints.sheets._template_spreadsheet_id", lambda: "template")
        self.copy = AsyncMock(side_effect=lambda **kw: "sheet_" + uuid.uuid4().hex)
        self.drive = SimpleNamespace(
            copy_template=self.copy, prepare_client_copy=AsyncMock(),
            make_public_view=AsyncMock(side_effect=lambda sid: f"https://docs.google.com/spreadsheets/d/{sid}/edit"),
            delete_file=AsyncMock(),
        )
        replace("api.endpoints.sheets.DriveService", lambda: self.drive)
        replace("api.endpoints.sheets.MasterSheetBuilder", lambda: SimpleNamespace(_svc=object()))
        replace("api.endpoints.sheets.apply_prototype_tab_layout", AsyncMock())
        replace("api.endpoints.sheets.SpreadsheetServiceConfigService", lambda: SimpleNamespace(ensure_config=AsyncMock()))
        self.schedule = AsyncMock()
        replace("api.endpoints.sheets.add_user_job", self.schedule)
        replace("api.endpoints.sheets.remove_user_job", lambda cid: None)
        replace("api.endpoints.sheets.run_client_backfill_tick", AsyncMock())
        self.verify = AsyncMock(return_value="seller_a")
        replace("api.endpoints.sheets.SellerInfoService", lambda key: SimpleNamespace(verify_sid=self.verify))
        self.now = datetime(2026, 9, 11, 4, 45, tzinfo=timezone.utc)
        replace("api.endpoints.sheets.utc_now", lambda: self.now)

    async def asyncTearDown(self):
        await asyncio.sleep(0)
        for p in reversed(self.patches):
            p.stop()
        await self.engine.dispose()
        async with self.root.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.root.dispose()

    async def create(self, owner=101, sid="seller_a", name="Shop A", cabinet_id=None, key="key-a"):
        self.verify.return_value = sid
        return await sheets.create_sheet(sheets.CreateSheetRequest(
            user_id=owner, cabinet_name=name, cabinet_id=cabinet_id,
            wb_api_key_encrypted=encrypt_key(key), key_received_at=self.now,
        ))

    async def test_two_cabinets_isolated_and_duplicate_add_idempotent(self):
        a = await self.create()
        b = await self.create(sid="seller_b", name="Shop B")
        duplicate = await self.create()
        self.assertNotEqual(a.cabinet_id, b.cabinet_id)
        self.assertEqual(a.cabinet_id, duplicate.cabinet_id)
        self.assertEqual(self.copy.await_count, 2)
        self.assertEqual(self.copy.await_args_list[1].kwargs["new_title"], "Prime Seller WB StatisticRNP - Shop B")
        async with self.session() as db:
            cabinets = (await db.execute(select(UserSheet))).scalars().all()
            self.assertEqual(len({c.client_id for c in cabinets}), 2)
            notes = (await db.execute(select(CabinetNotification))).scalars().all()
            self.assertEqual(len(notes), 0)  # Enqueued only after the workbook is ready.
            runtime = ClientRuntimeService()
            await runtime.upsert_progress(db, client_id=cabinets[0].client_id, stream_key="backfill_funnel", cursor_int=12)
            await runtime.upsert_progress(db, client_id=cabinets[1].client_id, stream_key="backfill_funnel", cursor_int=2)
            progress = (await db.execute(select(ClientSyncProgress))).scalars().all()
            self.assertEqual({p.cursor_int for p in progress}, {2, 12})
        self.assertEqual([c["cabinet_id"] for c in (await sheets.list_cabinets(101))["items"]], [a.cabinet_id, b.cabinet_id])
        self.assertEqual((await sheets.list_cabinets(999))["items"], [])

    async def test_backfill_uses_cabinet_ids_and_notifies_real_owner(self):
        from services.backfill_coordinator import _load_backfilling_clients, _load_client_state
        from services.cabinet_notifier import send_cabinet_message
        a = await self.create()
        b = await self.create(sid="seller_b", name="Shop B", key="key-b")
        self.assertEqual(await _load_backfilling_clients(), [a.cabinet_id, b.cabinet_id])
        self.assertEqual((await _load_client_state(a.cabinet_id))[2], "key-a")
        self.assertEqual((await _load_client_state(b.cabinet_id))[2], "key-b")
        with patch("services.cabinet_notifier.send_telegram_message", AsyncMock()) as notify:
            await send_cabinet_message(cabinet_id=b.cabinet_id, text="test")
            self.assertEqual(notify.await_args.kwargs["chat_id"], 101)
            self.assertIn("Shop B", notify.await_args.kwargs["text"])

    async def test_wrong_seller_or_owner_never_changes_key(self):
        a = await self.create()
        async with self.session() as db:
            original = (await db.get(UserSheet, a.cabinet_id)).wb_api_key_encrypted
        for owner, sid, code in [(101, "seller_b", 409), (999, "seller_a", 404)]:
            with self.assertRaises(sheets.HTTPException) as raised:
                await self.create(owner=owner, sid=sid, cabinet_id=a.cabinet_id, key="wrong")
            self.assertEqual(raised.exception.status_code, code)
        async with self.session() as db:
            self.assertEqual((await db.get(UserSheet, a.cabinet_id)).wb_api_key_encrypted, original)

    async def test_verification_failure_does_not_provision(self):
        self.verify.side_effect = RuntimeError("429")
        with self.assertRaises(sheets.HTTPException):
            await self.create()
        self.copy.assert_not_awaited()
        async with self.session() as db:
            self.assertEqual(list((await db.execute(select(UserSheet))).scalars()), [])

    async def test_elapsed_time_and_rotation_do_not_publish_an_incomplete_workbook(self):
        a = await self.create()
        self.assertEqual(a.sheet_url, "")
        self.assertIsNone(a.link_available_at)
        self.now += timedelta(hours=7, minutes=59)
        self.assertFalse((await sheets.get_sheet_status(101, a.cabinet_id)).share_ready)
        updated = await self.create(cabinet_id=a.cabinet_id, key="key-new")
        self.assertEqual(updated.link_available_at, a.link_available_at)
        self.now += timedelta(minutes=1)
        status = await sheets.get_sheet_status(101, a.cabinet_id)
        self.assertFalse(status.share_ready)
        self.assertFalse(status.sheet_url)
        async with self.session() as db:
            notes = (await db.execute(select(CabinetNotification))).scalars().all()
            self.assertEqual(len(notes), 0)

    async def test_owner_lookup_requires_selection_with_multiple_cabinets(self):
        await self.create()
        await self.create(sid="seller_b")
        with self.assertRaises(sheets.HTTPException) as raised:
            await sheets.get_sheet_status(101)
        self.assertEqual(raised.exception.status_code, 409)

    async def test_delete_owner_removes_all_cabinets_and_outbox_only_for_owner(self):
        await self.create()
        await self.create(sid="seller_b")
        other = await self.create(owner=999, sid="seller_c")
        async with self.session() as db:
            for cabinet in (await db.scalars(select(UserSheet))).all():
                db.add(CabinetNotification(cabinet_id=cabinet.id, user_id=cabinet.telegram_id,
                    cabinet_name=cabinet.cabinet_name, sheet_url=cabinet.spreadsheet_url, due_at=self.now))
        await sheets.delete_account(sheets.DeleteAccountRequest(user_id=101, service_mode="free_rnp"))
        async with self.session() as db:
            self.assertEqual([c.id for c in (await db.execute(select(UserSheet))).scalars()], [other.cabinet_id])
            self.assertEqual([n.user_id for n in (await db.execute(select(CabinetNotification))).scalars()], [999])
            self.assertEqual(len((await db.execute(select(ClientAccount))).scalars().all()), 1)

    async def test_delete_single_preserves_other_cabinets_owner_subscription_and_quota(self):
        from database.models import (ClientPlatform, ClientSubscription, SubscriptionState,
                                     ClientSyncJob, ManualInputValue, WBRequestBudget, WBRequestPage)
        from services.initial_load import latest_initial_job
        a = await self.create()
        b = await self.create(sid="seller_b", name="Shop B")
        foreign = await self.create(owner=999, sid="seller_c")
        deadline = self.now + timedelta(days=1)
        async with self.session() as db:
            owner = ClientAccount(platform=ClientPlatform.TELEGRAM, platform_user_id="101")
            db.add(owner)
            await db.flush()
            owner_id = owner.id
            subscription = ClientSubscription(client_id=owner_id, state=SubscriptionState.ACTIVE,
                                               started_at=self.now, expires_at=self.now + timedelta(days=30))
            db.add(subscription)
            db.add(WBRequestBudget(key="seller-quota", next_allowed_at=deadline))
            cabinets = (await db.scalars(select(UserSheet).order_by(UserSheet.id))).all()
            target_client = cabinets[0].client_id
            old_sheet = cabinets[0].spreadsheet_id
            preserved_sheets = {c.spreadsheet_id for c in cabinets[1:]}
            for cabinet in cabinets:
                scope = f"scope-{cabinet.id}"
                db.add(ClientSyncProgress(client_id=cabinet.client_id, stream_key="backfill_ads",
                                         checkpoint_json={"request_scope": scope}))
                db.add(WBRequestPage(scope=scope, key="cached-page", payload={"data": [cabinet.id]}))
                db.add(CabinetNotification(cabinet_id=cabinet.id, user_id=cabinet.telegram_id,
                    cabinet_name=cabinet.cabinet_name, sheet_url=cabinet.spreadsheet_url, due_at=self.now))
                db.add(ManualInputValue(spreadsheet_id=cabinet.spreadsheet_id, entity_type="sku",
                    entity_key="sku-1", field_key="cost", report_date=self.now.date(), value_json="100"))
            await db.flush()
            subscription_id = subscription.id
        result = await sheets.delete_cabinet(sheets.DeleteCabinetRequest(user_id=101, cabinet_id=a.cabinet_id))
        self.assertTrue(result.deleted)
        self.assertEqual(result.cabinet_id, a.cabinet_id)
        self.drive.delete_file.assert_awaited_once_with(old_sheet)
        async with self.session() as db:
            self.assertEqual(set(await db.scalars(select(UserSheet.id))), {b.cabinet_id, foreign.cabinet_id})
            self.assertEqual(set(await db.scalars(select(CabinetNotification.cabinet_id))), {b.cabinet_id, foreign.cabinet_id})
            self.assertEqual(set(await db.scalars(select(ManualInputValue.spreadsheet_id))), preserved_sheets)
            self.assertIsNone(await db.get(ClientAccount, target_client))
            self.assertIsNotNone(await db.get(ClientAccount, owner_id))
            self.assertEqual((await db.get(ClientSubscription, subscription_id)).state, SubscriptionState.ACTIVE)
            self.assertEqual((await db.get(WBRequestBudget, "seller-quota")).next_allowed_at, deadline)
            self.assertEqual(set(await db.scalars(select(WBRequestPage.scope))),
                             {f"scope-{b.cabinet_id}", f"scope-{foreign.cabinet_id}"})
            self.assertEqual(len(list(await db.scalars(select(ClientSyncJob)))), 2)
        recreated = await self.create()
        self.assertNotEqual(recreated.cabinet_id, a.cabinet_id)
        async with self.session() as db:
            cabinet = await db.get(UserSheet, recreated.cabinet_id)
            self.assertNotEqual(cabinet.spreadsheet_id, old_sheet)
            self.assertIsNone(cabinet.link_available_at)
            job = await latest_initial_job(db, cabinet.client_id)
            self.assertEqual((job.target_date_to - job.target_date_from).days + 1, 90)

    async def test_single_delete_rejects_foreign_or_missing_before_side_effects(self):
        from services.client_tasks import is_client_paused
        a = await self.create()
        for owner, cabinet_id in [(999, a.cabinet_id), (101, a.cabinet_id + 1000)]:
            with patch.object(sheets, "remove_user_job") as remove, \
                 patch.object(sheets, "cancel_client_tasks", AsyncMock()) as cancel:
                with self.assertRaises(sheets.HTTPException) as raised:
                    await sheets.delete_cabinet(sheets.DeleteCabinetRequest(user_id=owner, cabinet_id=cabinet_id))
                self.assertEqual(raised.exception.status_code, 404)
                remove.assert_not_called()
                cancel.assert_not_awaited()
                self.assertFalse(is_client_paused(cabinet_id))
        self.drive.delete_file.assert_not_awaited()
        async with self.session() as db:
            self.assertTrue((await db.get(UserSheet, a.cabinet_id)).is_active)

    async def test_single_delete_drive_failure_is_retryable_and_other_cabinet_stays_active(self):
        from services.client_tasks import is_client_paused
        a = await self.create()
        b = await self.create(sid="seller_b")
        self.drive.delete_file.side_effect = RuntimeError("Drive unavailable")
        request = sheets.DeleteCabinetRequest(user_id=101, cabinet_id=a.cabinet_id)
        with self.assertRaises(sheets.HTTPException) as raised:
            await sheets.delete_cabinet(request)
        self.assertEqual(raised.exception.status_code, 502)
        self.assertFalse(is_client_paused(a.cabinet_id))
        async with self.session() as db:
            self.assertFalse((await db.get(UserSheet, a.cabinet_id)).is_active)
            self.assertTrue((await db.get(UserSheet, b.cabinet_id)).is_active)
        self.drive.delete_file.side_effect = None
        self.assertTrue((await sheets.delete_cabinet(request)).deleted)
        with self.assertRaises(sheets.HTTPException) as raised:
            await sheets.delete_cabinet(request)
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(self.drive.delete_file.await_count, 2)

    async def test_single_delete_cancels_only_target_tasks(self):
        from services.client_tasks import track_client_task, is_client_paused
        a = await self.create()
        b = await self.create(sid="seller_b")
        async def work(cabinet_id, started):
            async with track_client_task(cabinet_id):
                started.set()
                await asyncio.sleep(60)
        started_a, started_b = asyncio.Event(), asyncio.Event()
        task_a = asyncio.create_task(work(a.cabinet_id, started_a))
        task_b = asyncio.create_task(work(b.cabinet_id, started_b))
        try:
            await started_a.wait()
            await started_b.wait()
            async def delete_file(spreadsheet_id):
                self.assertTrue(is_client_paused(a.cabinet_id))
                self.assertFalse(is_client_paused(b.cabinet_id))
            self.drive.delete_file.side_effect = delete_file
            await sheets.delete_cabinet(sheets.DeleteCabinetRequest(user_id=101, cabinet_id=a.cabinet_id))
            self.assertTrue(task_a.cancelled())
            self.assertFalse(task_b.done())
        finally:
            task_a.cancel()
            task_b.cancel()
            await asyncio.gather(task_a, task_b, return_exceptions=True)

    async def test_replacement_cancels_old_running_job_without_resetting_wb_deadline(self):
        from database.models import ClientSyncJob, SyncJobStatus, SyncJobType
        from services.client_tasks import track_client_task, is_client_paused
        a = await self.create()
        async with self.session() as db:
            cabinet = await db.get(UserSheet, a.cabinet_id)
            runtime = ClientRuntimeService()
            job = await runtime.create_sync_job(
                db, client_id=cabinet.client_id, worker_id=None,
                job_type=SyncJobType.NIGHTLY_UPDATE, status=SyncJobStatus.RUNNING,
            )
            job_id = job.id
            await runtime.upsert_progress(
                db, client_id=cabinet.client_id, stream_key="backfill_funnel",
                checkpoint_json={"status": "rate_limited", "next_allowed_at": 9999999999},
            )
        started = asyncio.Event()
        async def old_job():
            async with track_client_task(a.cabinet_id):
                started.set()
                await asyncio.sleep(60)
        task = asyncio.create_task(old_job())
        await started.wait()
        await self.create(cabinet_id=a.cabinet_id, key="new")
        self.assertTrue(task.cancelled())
        self.assertFalse(is_client_paused(a.cabinet_id))
        async with self.session() as db:
            self.assertEqual((await db.get(ClientSyncJob, job_id)).status, SyncJobStatus.CANCELED)
            progress = (await db.execute(select(ClientSyncProgress))).scalar_one()
            self.assertEqual(progress.checkpoint_json["next_allowed_at"], 9999999999)

    async def test_migration_preserves_legacy_rows_and_is_repeatable(self):
        import importlib.util
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        path = Path(__file__).parents[1] / "sheetsStatistic/alembic/versions/20260911_01_cabinets.py"
        spec = importlib.util.spec_from_file_location("cabinet_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        async with self.engine.begin() as conn:
            await conn.execute(text("DROP TABLE cabinet_notification"))
            for col in ("client_id", "seller_sid", "cabinet_name", "link_available_at"):
                await conn.execute(text(f"ALTER TABLE user_sheets DROP COLUMN {col} CASCADE"))
            await conn.execute(text("CREATE UNIQUE INDEX legacy_unique_owner ON user_sheets (telegram_id)"))
            await conn.execute(text("INSERT INTO user_sheets (telegram_id, is_active, update_offset_minutes) VALUES (101, true, 0)"))
            def upgrade(sync_conn):
                with Operations.context(MigrationContext.configure(sync_conn)):
                    migration.upgrade()
                    migration.upgrade()
            await conn.run_sync(upgrade)
        async with self.session() as db:
            legacy = (await db.execute(select(UserSheet))).scalar_one()
            self.assertEqual(legacy.telegram_id, 101)
            self.assertIsNone(legacy.client_id)
        await self.create()
        await self.create(sid="seller_b")

    async def test_concurrent_duplicate_creates_one_table(self):
        a, b = await asyncio.gather(self.create(), self.create())
        self.assertEqual(a.cabinet_id, b.cabinet_id)
        self.assertEqual(self.copy.await_count, 1)


    async def test_other_owner_cannot_add_active_or_inactive_seller(self):
        cabinet = await self.create()
        async with self.session() as db:
            original = (await db.get(UserSheet, cabinet.cabinet_id)).wb_api_key_encrypted
        for active, key in [(True, "key-a"), (True, "different-token"), (False, "another-token")]:
            async with self.session() as db:
                (await db.get(UserSheet, cabinet.cabinet_id)).is_active = active
            with self.assertRaises(sheets.HTTPException) as raised:
                await self.create(owner=202, key=key, name="Other customer")
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(raised.exception.detail, {
                "code": "CABINET_ALREADY_CONNECTED",
                "message": "Этот кабинет уже подключён к сервису. Для восстановления доступа или переноса обратитесь в поддержку.",
            })
        self.assertEqual(self.copy.await_count, 1)
        self.assertEqual(self.schedule.await_count, 1)
        async with self.session() as db:
            row = (await db.execute(select(UserSheet))).scalar_one()
            self.assertEqual(row.wb_api_key_encrypted, original)
            self.assertEqual(row.telegram_id, 101)
            self.assertEqual(len((await db.scalars(select(ClientAccount))).all()), 1)
            self.assertEqual(len((await db.scalars(select(CabinetNotification))).all()), 0)
        # A different seller remains available to the other owner.
        await self.create(owner=202, sid="seller_b")

    async def test_same_owner_new_token_add_is_idempotent_and_explicit_rotation_works(self):
        cabinet = await self.create()
        async with self.session() as db:
            original = (await db.get(UserSheet, cabinet.cabinet_id)).wb_api_key_encrypted
        duplicate = await self.create(key="new-token")
        self.assertEqual(duplicate.cabinet_id, cabinet.cabinet_id)
        async with self.session() as db:
            self.assertEqual((await db.get(UserSheet, cabinet.cabinet_id)).wb_api_key_encrypted, original)
        await self.create(cabinet_id=cabinet.cabinet_id, key="new-token")
        async with self.session() as db:
            self.assertNotEqual((await db.get(UserSheet, cabinet.cabinet_id)).wb_api_key_encrypted, original)
        self.assertEqual(self.copy.await_count, 1)

    async def test_concurrent_different_owners_create_only_one_connection(self):
        verified = asyncio.Event()
        arrivals = 0
        async def verify():
            nonlocal arrivals
            arrivals += 1
            if arrivals == 2:
                verified.set()
            await verified.wait()
            return "seller_a"
        self.verify.side_effect = verify
        results = await asyncio.wait_for(asyncio.gather(
            self.create(owner=101), self.create(owner=202, key="different-token"),
            return_exceptions=True,
        ), timeout=15)
        errors = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], sheets.HTTPException)
        self.assertEqual(errors[0].status_code, 409)
        self.assertEqual(errors[0].detail["code"], "CABINET_ALREADY_CONNECTED")
        self.assertEqual(self.copy.await_count, 1)
        self.assertEqual(self.schedule.await_count, 1)

    async def test_database_blocks_duplicate_without_api(self):
        await self.create()
        with self.assertRaises(IntegrityError):
            async with self.session() as db:
                db.add(UserSheet(telegram_id=202, seller_sid="seller_a", is_active=False))
                await db.flush()

    async def test_global_seller_migration_preserves_rows_and_is_repeatable(self):
        cabinet = await self.create()
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE user_sheets DROP CONSTRAINT uq_cabinet_seller"))
        async with self.session() as db:
            db.add_all([UserSheet(telegram_id=202), UserSheet(telegram_id=303)])
        async with self.engine.begin() as conn:
            await conn.run_sync(_upgrade_global_seller)
            await conn.run_sync(_upgrade_global_seller)
        async with self.session() as db:
            rows = (await db.scalars(select(UserSheet))).all()
            self.assertEqual(len(rows), 3)
            self.assertEqual((await db.get(UserSheet, cabinet.cabinet_id)).seller_sid, "seller_a")
        with self.assertRaises(IntegrityError):
            async with self.session() as db:
                db.add(UserSheet(telegram_id=404, seller_sid="seller_a"))
                await db.flush()

    async def test_global_seller_migration_stops_on_duplicates_without_data_loss(self):
        await self.create()
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE user_sheets DROP CONSTRAINT uq_cabinet_seller"))
        async with self.session() as db:
            db.add(UserSheet(telegram_id=202, seller_sid="seller_a", is_active=False))
        with self.assertRaisesRegex(RuntimeError, "existing duplicate seller_sid"):
            async with self.engine.begin() as conn:
                await conn.run_sync(_upgrade_global_seller)
        async with self.session() as db:
            rows = (await db.scalars(select(UserSheet))).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual({r.telegram_id for r in rows}, {101, 202})
            self.assertEqual({r.seller_sid for r in rows}, {"seller_a"})


def _upgrade_global_seller(connection):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).parents[1] / "sheetsStatistic/alembic/versions/20260920_01_unique_seller.py"
    spec = importlib.util.spec_from_file_location("global_seller_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()


if __name__ == "__main__":
    unittest.main()

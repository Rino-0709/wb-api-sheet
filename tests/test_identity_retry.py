"""Offline identity retry contract tests; run with PYTHONPATH=sheetsStatistic."""
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from api.endpoints import sheets
from services.wildberries.client import WBRetryLaterError
from services.wildberries.seller_info import SellerInfoService


class IdentityRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_preserves_wait_and_stops_before_side_effects(self):
        now = datetime(2026, 9, 20, 11, 22, 16, tzinfo=timezone.utc)
        for cabinet_id in (None, 1):
            for status, expected_http, code in (
                (0, 429, "WB_IDENTITY_RATE_LIMITED"),
                (429, 429, "WB_IDENTITY_RATE_LIMITED"),
                (503, 503, "WB_IDENTITY_UNAVAILABLE"),
            ):
                with self.subTest(cabinet_id=cabinet_id, status=status):
                    db = AsyncMock()

                    @asynccontextmanager
                    async def session():
                        yield db

                    failure = WBRetryLaterError(
                        method="GET", path="/api/v1/seller-info", status=status,
                        retry_after_seconds=86319.25, url="private-upstream-details",
                    )
                    with patch.object(sheets, "get_session", session), \
                         patch.object(sheets, "_lock_owner", AsyncMock()), \
                         patch.object(sheets, "_owned_cabinet", AsyncMock()), \
                         patch.object(sheets, "_template_spreadsheet_id", return_value="template"), \
                         patch.object(sheets, "decrypt_key", return_value="private-token"), \
                         patch.object(sheets, "utc_now", return_value=now), \
                         patch.object(sheets, "SellerInfoService", return_value=SimpleNamespace(verify_sid=AsyncMock(side_effect=failure))), \
                         patch.object(sheets, "DriveService") as drive, \
                         patch.object(sheets, "_lock_seller", AsyncMock()) as seller_lock:
                        with self.assertRaises(HTTPException) as caught:
                            await sheets.create_sheet(sheets.CreateSheetRequest(
                                user_id=101, wb_api_key_encrypted="encrypted", cabinet_id=cabinet_id,
                            ))
                        error = caught.exception
                        self.assertEqual(error.status_code, expected_http)
                        self.assertEqual(error.detail["code"], code)
                        self.assertEqual(error.headers["Retry-After"], "86320")
                        self.assertEqual(error.detail["retry_after_seconds"], 86320)
                        self.assertEqual(error.detail["retry_at"], (now + timedelta(seconds=86320)).isoformat())
                        self.assertNotIn("private", str(error.detail))
                        drive.assert_not_called()
                        seller_lock.assert_not_awaited()
                        db.execute.assert_not_awaited()

    async def test_cached_deadline_returns_typed_wait_without_http(self):
        service = SellerInfoService("offline-test-key")
        entry = {service._cache_key(): {"attempt_ts": 1000, "next_allowed_at": 90000}}
        with patch.object(service, "_get_cached", return_value=None), \
             patch.object(service, "_read_disk_payload", return_value=entry), \
             patch("services.wildberries.seller_info.time.time", return_value=1100), \
             patch.object(service, "_fetch_remote", AsyncMock()) as fetch:
            with self.assertRaises(WBRetryLaterError) as caught:
                await service.verify_sid()
            self.assertEqual(caught.exception.status, 0)
            self.assertEqual(caught.exception.retry_after_seconds, 88900)
            fetch.assert_not_awaited()

    async def test_verified_cache_still_works_during_cooldown(self):
        service = SellerInfoService("offline-cache-key")
        with patch.object(service, "_get_cached", return_value={"sid": "verified-seller"}), \
             patch.object(service, "_remaining_wait", return_value=86400), \
             patch.object(service, "_fetch_remote", AsyncMock()) as fetch:
            self.assertEqual(await service.verify_sid(), "verified-seller")
            fetch.assert_not_awaited()

    async def test_remote_rate_limit_propagates_without_caching_identity(self):
        service = SellerInfoService("offline-remote-key")
        failure = WBRetryLaterError(method="GET", path=service._PATH, status=429,
                                    retry_after_seconds=86400, url="offline")
        with patch.object(service, "_get_cached", return_value=None), \
             patch.object(service, "_remaining_wait", return_value=0), \
             patch.object(service, "_fetch_remote", AsyncMock(side_effect=failure)), \
             patch.object(service, "_write_disk_cache") as write:
            with self.assertRaises(WBRetryLaterError) as caught:
                await service.verify_sid()
            self.assertIs(caught.exception, failure)
            write.assert_not_called()

    def test_expired_cache_deadline_does_not_extend_wait(self):
        service = SellerInfoService("offline-expired-key")
        for entry in (None, {}, {service._cache_key(): {"attempt_ts": 1, "next_allowed_at": 100}}):
            with self.subTest(entry=entry), \
                 patch.object(service, "_read_disk_payload", return_value=entry), \
                 patch("services.wildberries.seller_info.time.time", return_value=100000):
                self.assertEqual(service._remaining_wait(), 0)
                self.assertFalse(service._recent_attempt())


if __name__ == "__main__":
    unittest.main()

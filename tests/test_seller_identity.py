"""Identity checks use WB responses, never stale identity or decoded JWT claims."""
import unittest
from unittest.mock import AsyncMock, Mock

from services.wildberries.seller_info import SellerInfoService
from services.wildberries.client import WBRetryLaterError


class SellerIdentityTests(unittest.IsolatedAsyncioTestCase):
    def service(self):
        service = SellerInfoService("dummy-identity-key")
        service._get_cached = Mock(return_value=None)
        service._remaining_wait = Mock(return_value=0)
        service._write_last_attempt = Mock()
        service._write_disk_cache = Mock()
        service._fetch_remote = AsyncMock(return_value={"sid": "verified-seller"})
        return service

    async def test_identity_from_verified_response(self):
        service = self.service()
        self.assertEqual(await service.verify_sid(), "verified-seller")
        service._fetch_remote.assert_awaited_once()

    async def test_recent_attempt_prevents_another_request(self):
        service = self.service()
        service._remaining_wait.return_value = 60
        with self.assertRaises(WBRetryLaterError) as caught:
            await service.verify_sid()
        self.assertEqual(caught.exception.status, 0)
        self.assertEqual(caught.exception.retry_after_seconds, 60)
        service._fetch_remote.assert_not_awaited()
        service._write_disk_cache.assert_not_called()

    async def test_no_stale_fallback_or_retry_on_wb_failure(self):
        service = self.service()
        service._fetch_remote.side_effect = PermissionError("unauthorized")
        with self.assertRaises(PermissionError):
            await service.verify_sid()
        service._fetch_remote.assert_awaited_once()
        service._get_cached.assert_called_once_with()
        service._write_disk_cache.assert_not_called()

    async def test_missing_identity_is_rejected(self):
        service = self.service()
        service._fetch_remote.return_value = {"name": "not an identity"}
        with self.assertRaises(ValueError):
            await service.verify_sid()
        service._write_disk_cache.assert_not_called()


if __name__ == "__main__":
    unittest.main()

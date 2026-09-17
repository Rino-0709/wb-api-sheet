from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from api.deps import verify_client_api_key
from api.endpoints import daily_digest as api


@pytest.mark.asyncio
async def test_client_key_not_sheet_or_admin_key():
    settings = SimpleNamespace(client_bot_api_key=SecretStr('client'),
                               admin_bot_api_key=SecretStr('admin'), api_key=SecretStr('master'))
    with patch('api.deps.settings', settings):
        assert await verify_client_api_key('client') == 'client'
        for key in ('admin', 'master', 'sheet.v1.fake', ''):
            with pytest.raises(HTTPException) as error:
                await verify_client_api_key(key)
            assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_due_before_ten_never_queries_database():
    with patch.object(api, 'datetime') as clock, patch.object(api, 'get_session') as db:
        clock.now.return_value = datetime(2026, 9, 17, 6, 59, tzinfo=timezone.utc)
        assert await api.due_digests() == {'items': []}
        db.assert_not_called()


@pytest.mark.asyncio
async def test_unknown_owner_or_cabinet_denied():
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session = MagicMock(execute=AsyncMock(return_value=result))
    @asynccontextmanager
    async def db():
        yield session
    with patch.object(api, 'datetime') as clock, patch.object(api, 'get_session', db):
        clock.now.return_value = datetime(2026, 9, 17, 7, tzinfo=timezone.utc)
        with pytest.raises(HTTPException) as error:
            await api.get_digest(11, 7)
    assert error.value.status_code == 404
    query = session.execute.call_args.args[0]
    assert query.compile().params['telegram_id_1'] == 11
    assert query.compile().params['id_1'] == 7
    assert session.execute.await_count == 1

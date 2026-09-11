import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from api import deps


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(deps.settings, "api_key", SecretStr("master"))
    monkeypatch.setattr(deps.settings, "client_bot_api_key", SecretStr("client"))
    monkeypatch.setattr(deps.settings, "admin_bot_api_key", SecretStr("admin"))


@pytest.mark.asyncio
async def test_client_cannot_admin(keys):
    assert await deps.verify_api_key("client") == "client"
    with pytest.raises(HTTPException) as error:
        await deps.verify_admin_api_key("client")
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_use_both_scopes(keys):
    assert await deps.verify_admin_api_key("admin") == "admin"
    assert await deps.verify_api_key("admin") == "admin"


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["", "wrong", "master", "\u00e9"])
async def test_other_keys_denied(keys, key):
    for verify in (deps.verify_api_key, deps.verify_admin_api_key):
        with pytest.raises(HTTPException):
            await verify(key)


@pytest.mark.asyncio
async def test_legacy_configuration_only(monkeypatch, keys):
    monkeypatch.setattr(deps.settings, "client_bot_api_key", SecretStr(""))
    monkeypatch.setattr(deps.settings, "admin_bot_api_key", SecretStr(""))
    assert await deps.verify_api_key("master") == "master"
    assert await deps.verify_admin_api_key("master") == "master"


@pytest.mark.asyncio
async def test_partial_configuration_fails_closed(monkeypatch, keys):
    monkeypatch.setattr(deps.settings, "admin_bot_api_key", SecretStr(""))
    with pytest.raises(HTTPException):
        await deps.verify_admin_api_key("master")

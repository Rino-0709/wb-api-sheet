import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from presentation_api.app import create_app
from presentation_api.config import Settings
from presentation_api.database import migrate
from presentation_api.models import SeedDocument
from presentation_api.registry import StoreRegistry
from presentation_api.store import PresentationStore
from presentation_api.tests.fixtures import seed_document
from presentation_api.tests.test_postgres import commit_body

BASE = "/api/presentation/v1"
AUTH = BASE + "/auth"
COOKIE = "ps_presentation_session"
KEY = "synthetic-local-test-key"
PASSWORD = "synthetic-test-password-only"
OWNER_NAME = "\u0412\u043b\u0430\u0434\u0435\u043b\u0435\u0446"
ANNA_NAME = "\u0410\u043d\u043d\u0430"


def accounts_document():
    return {"accounts": [
        {"login": "owner", "display_name": OWNER_NAME, "role": "owner", "password": PASSWORD},
        {"login": "anna", "display_name": ANNA_NAME, "role": "admin", "password": PASSWORD},
    ]}


def seed_cli(file, root, *, env_changes=None):
    env = {
        **os.environ,
        "PRESENTATION_DATABASE_URL": os.environ["PRESENTATION_TEST_DATABASE_URL"],
        "PRESENTATION_WORKSPACE_ID": root + "_not_the_root",
    }
    env.pop("PRESENTATION_API_KEY", None)
    env.update(env_changes or {})
    return subprocess.run(
        [sys.executable, "-m", "presentation_api.auth_cli", "seed-users", str(file), "--root", root],
        cwd=Path(__file__).resolve().parents[2], env=env,
        capture_output=True, text=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


@asynccontextmanager
async def auth_client(workspace, monkeypatch):
    monkeypatch.setenv("PRESENTATION_DATABASE_URL", os.environ["PRESENTATION_TEST_DATABASE_URL"])
    monkeypatch.setenv("PRESENTATION_API_KEY", KEY)
    monkeypatch.setenv("PRESENTATION_WORKSPACE_ID", workspace)
    monkeypatch.setenv("PRESENTATION_AUTH_ENABLED", "1")
    app = create_app(Settings.from_env())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://localhost:8100", headers={"x-presentation-key": KEY},
        ) as client:
            yield client


@pytest_asyncio.fixture
async def auth_api(database, store, monkeypatch):
    await store.seed(SeedDocument.model_validate(seed_document()))
    async with auth_client(database[1], monkeypatch) as client:
        yield client


@pytest_asyncio.fixture
async def users(database, store, tmp_path):
    pool, root = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    file = tmp_path / "synthetic-accounts.json"
    file.write_text(json.dumps(accounts_document()), encoding="utf-8")
    result = await asyncio.to_thread(seed_cli, file, root)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"seeded": 2}
    rows = await pool.fetch("""
        SELECT id, login, display_name, role FROM public.presentation_auth_users
        WHERE root_workspace_id=$1 ORDER BY login
    """, root)
    return {row["login"]: {**dict(row), "id": str(row["id"])} for row in rows}


async def login(client, login_name="owner", password=PASSWORD):
    return await client.post(AUTH + "/login", json={"login": login_name, "password": password})


@pytest.mark.asyncio
async def test_seed_cli_creates_accounts_without_api_key_or_store_ownership(database, store, tmp_path):
    pool, root = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    file = tmp_path / "synthetic-seed.json"
    file.write_text(json.dumps(accounts_document()), encoding="utf-8")
    result = await asyncio.to_thread(seed_cli, file, root)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"seeded": 2}
    rows = await pool.fetch("SELECT * FROM public.presentation_auth_users WHERE root_workspace_id=$1 ORDER BY login", root)
    assert [row["login"] for row in rows] == ["anna", "owner"]
    assert all(PASSWORD not in str(dict(row)) for row in rows)
    assert rows[0]["password_hash"] != rows[1]["password_hash"]
    assert (await asyncio.to_thread(seed_cli, file, root)).returncode == 0
    assert await pool.fetch("SELECT * FROM public.presentation_auth_users WHERE root_workspace_id=$1 ORDER BY login", root) == rows


def test_auth_flag_defaults_off_and_loads_explicitly(monkeypatch):
    monkeypatch.setenv("PRESENTATION_DATABASE_URL", "postgresql://localhost/primeseller_presentation_test")
    monkeypatch.setenv("PRESENTATION_API_KEY", KEY)
    monkeypatch.delenv("PRESENTATION_AUTH_ENABLED", raising=False)
    assert Settings.from_env().auth_enabled is False
    monkeypatch.setenv("PRESENTATION_AUTH_ENABLED", "1")
    assert Settings.from_env().auth_enabled is True
    monkeypatch.setenv("PRESENTATION_AUTH_ENABLED", "0")
    assert Settings.from_env().auth_enabled is False
    monkeypatch.setenv("PRESENTATION_AUTH_ENABLED", "typo")
    with pytest.raises(ValueError):
        Settings.from_env()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [
    ("GET", "/stores"), ("GET", "/bootstrap"), ("POST", "/commit"),
    ("GET", "/bootstrap?store=missing"),
])
async def test_enabled_data_routes_require_active_cookie_before_data_or_parsing(auth_api, method, path):
    response = await auth_api.request(method, BASE + path, content="invalid")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


@pytest.mark.asyncio
async def test_anonymous_auth_contract_does_not_list_available_users(auth_api):
    assert (await auth_api.get(AUTH + "/session")).status_code == 401
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": str(uuid4())})).status_code == 403
    for _ in range(2):
        assert (await auth_api.post(AUTH + "/logout", json={})).json() == {"ok": True}


@pytest.mark.asyncio
async def test_disabled_auth_preserves_legacy_data_access(api, store):
    await store.seed(SeedDocument.model_validate(seed_document()))
    assert (await api.get(BASE + "/stores")).status_code == 200
    assert (await api.get(BASE + "/bootstrap")).status_code == 200
    assert (await api.post(BASE + "/commit", json=commit_body())).status_code == 200


@pytest.mark.asyncio
async def test_login_sets_private_30_day_cookie_and_stores_only_hashes(users, auth_api, database):
    response = await login(auth_api)
    assert response.status_code == 200
    assert response.json() == {"user": users["owner"]}
    assert response.headers["cache-control"] == "no-store"
    cookie = SimpleCookie(response.headers["set-cookie"])[COOKIE]
    assert cookie["httponly"]
    assert cookie["samesite"].lower() == "lax"
    assert cookie["path"] == BASE
    assert int(cookie["max-age"]) == 30 * 24 * 60 * 60
    assert cookie["expires"] and not cookie["secure"]
    token = auth_api.cookies[COOKIE]
    assert len(token) >= 43
    pool, root = database
    session = await pool.fetchrow("SELECT * FROM public.presentation_auth_sessions WHERE root_workspace_id=$1", root)
    assert session["token_hash"] == hashlib.sha256(token.encode("ascii")).hexdigest()
    assert token not in str(dict(session)) and PASSWORD not in str(dict(session))
    assert 29 < (session["expires_at"] - datetime.now(timezone.utc)).total_seconds() / 86400 <= 30
    rows = await pool.fetch("SELECT * FROM public.presentation_auth_users WHERE root_workspace_id=$1 ORDER BY login", root)
    hashes = [row["password_hash"] for row in rows]
    assert len(set(hashes)) == 2  # Identical passwords must have independent salts.
    assert all(value.startswith("pbkdf2_sha256$600000$") for value in hashes)
    assert all(PASSWORD not in str(dict(row)) for row in rows)
    assert (await auth_api.get(AUTH + "/session")).json() == {"user": users["owner"]}
    assert (await auth_api.get(AUTH + "/accounts")).json() == {
        "items": [users["owner"]], "active_user_id": users["owner"]["id"],
    }


@pytest.mark.asyncio
async def test_wrong_credentials_are_uniform_and_never_mutate_session(users, auth_api):
    await login(auth_api)
    token = auth_api.cookies[COOKIE]
    bodies = []
    for name, password in (("owner", "wrong"), ("anna", "wrong"), ("missing", "wrong"), ("owner", ""), ("", PASSWORD)):
        response = await login(auth_api, name, password)
        assert response.status_code == 401
        assert "set-cookie" not in response.headers
        assert PASSWORD not in response.text
        bodies.append(response.json())
    assert all(body == bodies[0] for body in bodies)
    assert bodies[0]["error"]["code"] == "invalid_credentials"
    assert auth_api.cookies[COOKIE] == token
    assert (await auth_api.get(AUTH + "/session")).json() == {"user": users["owner"]}


@pytest.mark.asyncio
async def test_login_rotation_remembers_both_and_logout_removes_only_active(users, auth_api):
    await login(auth_api)
    old_token = auth_api.cookies[COOKIE]
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["anna"]["id"]})).status_code == 403
    assert (await login(auth_api, "anna")).json() == {"user": users["anna"]}
    assert auth_api.cookies[COOKIE] != old_token
    assert (await auth_api.get(AUTH + "/session", headers={"cookie": f"{COOKIE}={old_token}"})).status_code == 401
    remembered = (await auth_api.get(AUTH + "/accounts")).json()
    assert {row["login"] for row in remembered["items"]} == {"owner", "anna"}
    assert remembered["active_user_id"] == users["anna"]["id"]
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).json() == {"user": users["owner"]}
    assert (await auth_api.post(AUTH + "/logout", json={})).json() == {"ok": True}
    assert (await auth_api.get(AUTH + "/session")).status_code == 401
    assert (await auth_api.get(BASE + "/stores")).status_code == 401
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [users["anna"]], "active_user_id": None}
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).status_code == 403
    assert (await auth_api.post(AUTH + "/logout", json={})).json() == {"ok": True}
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["anna"]["id"]})).json() == {"user": users["anna"]}
    assert (await auth_api.post(AUTH + "/logout", json={})).json() == {"ok": True}
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}


@pytest.mark.asyncio
async def test_expired_session_cannot_access_switch_or_preserve_accounts(users, auth_api, database):
    await login(auth_api)
    pool, root = database
    await pool.execute("UPDATE public.presentation_auth_sessions SET expires_at=now()-interval '1 second' WHERE root_workspace_id=$1", root)
    assert (await auth_api.get(AUTH + "/session")).status_code == 401
    assert (await auth_api.get(BASE + "/bootstrap")).status_code == 401
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).status_code == 403
    assert (await login(auth_api, "anna")).status_code == 200
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [users["anna"]], "active_user_id": users["anna"]["id"]}


@pytest.mark.asyncio
async def test_sessions_persist_across_app_instances_but_not_across_roots(users, auth_api, database, monkeypatch):
    await login(auth_api)
    token = auth_api.cookies[COOKIE]
    _, root = database
    async with auth_client(root, monkeypatch) as restarted:
        restarted.cookies.set(COOKIE, token)
        assert (await restarted.get(AUTH + "/session")).json() == {"user": users["owner"]}
    async with auth_client(root + "_other", monkeypatch) as other:
        other.cookies.set(COOKIE, token)
        assert (await other.get(AUTH + "/session")).status_code == 401
        assert (await other.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}
        assert (await other.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).status_code == 403
        assert (await login(other)).status_code == 401


@pytest.mark.asyncio
async def test_two_accounts_share_all_three_stores_and_commit_capabilities(users, auth_api, database, store):
    pool, root = database
    targets = [PresentationStore(pool, root + "_linen"), PresentationStore(pool, root + "_travel")]
    try:
        registry = StoreRegistry(pool, root)
        for index, target in enumerate(targets):
            await target.seed(SeedDocument.model_validate(seed_document()))
            await registry.register(f"store_{index}", target.workspace_id, f"Store {index}")
        for revision, name in enumerate(("owner", "anna"), start=1):
            assert (await login(auth_api, name)).status_code == 200
            stores = (await auth_api.get(BASE + "/stores")).json()["items"]
            assert {item["id"] for item in stores} == {root, "store_0", "store_1"}
            for item in stores:
                params = {"store": item["id"]}
                assert (await auth_api.get(BASE + "/bootstrap", params=params)).json()["revision"] == revision
                response = await auth_api.post(BASE + "/commit", params=params, json=commit_body(revision))
                assert response.json() == {"revision": revision + 1}
    finally:
        await pool.execute("DELETE FROM public.presentation_workspaces WHERE workspace_id=ANY($1::text[])", [target.workspace_id for target in targets])


@pytest.mark.asyncio
async def test_auth_keeps_host_key_and_origin_guards_and_allows_keyed_cli_without_origin(users, auth_api):
    assert (await login(auth_api)).status_code == 200  # CLI/proxy may omit Origin, never the API key.
    for path in ("/session", "/accounts", "/login", "/switch", "/logout"):
        method = "GET" if path in {"/session", "/accounts"} else "POST"
        for headers, status in (
            ({"x-presentation-key": "wrong"}, 401),
            ({"origin": "https://evil.example"}, 403),
            ({"origin": "null"}, 403),
            ({"host": "evil.example"}, 400),
        ):
            assert (await auth_api.request(method, AUTH + path, headers=headers, json={})).status_code == status
    response = await auth_api.post(AUTH + "/login", headers={"origin": "http://localhost:5173"}, json={"login": "owner", "password": PASSWORD})
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ['{"password":"do-not-reflect"}', '{"login":"owner","login":"anna","password":"do-not-reflect"}', '{broken', '{"login":"owner","password":123}'])
async def test_invalid_login_body_has_safe_error_envelope(auth_api, body):
    response = await auth_api.post(AUTH + "/login", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert set(response.json()) == {"error"}
    assert "do-not-reflect" not in response.text


@pytest.mark.asyncio
async def test_seed_cli_is_idempotent_updates_metadata_without_rehashing_and_resets_explicitly(users, auth_api, database, tmp_path):
    pool, root = database
    await login(auth_api)
    old_hash = await pool.fetchval("SELECT password_hash FROM public.presentation_auth_users WHERE root_workspace_id=$1 AND login='owner'", root)
    file = tmp_path / "synthetic-update.json"
    account = {"login": "owner", "display_name": "Updated owner", "role": "owner"}
    file.write_text(json.dumps({"accounts": [account]}), encoding="utf-8")
    for _ in range(2):
        assert (await asyncio.to_thread(seed_cli, file, root)).returncode == 0
    row = await pool.fetchrow("SELECT * FROM public.presentation_auth_users WHERE root_workspace_id=$1 AND login='owner'", root)
    assert str(row["id"]) == users["owner"]["id"]
    assert row["password_hash"] == old_hash
    assert (await auth_api.get(AUTH + "/session")).json()["user"]["display_name"] == "Updated owner"
    file.write_text(json.dumps({"accounts": [{**account, "password": "synthetic-replacement"}]}), encoding="utf-8")
    assert (await asyncio.to_thread(seed_cli, file, root)).returncode == 0
    assert (await auth_api.get(AUTH + "/session")).status_code == 401
    assert (await auth_api.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).status_code == 403
    assert (await login(auth_api)).status_code == 401
    assert (await login(auth_api, password="synthetic-replacement")).status_code == 200


@pytest.mark.asyncio
async def test_seed_cli_is_atomic_and_never_prints_passwords_or_connection_details(users, database, tmp_path):
    pool, root = database
    file = tmp_path / "invalid-accounts.json"
    invalid = {"accounts": [
        {"login": "owner", "display_name": "Must roll back", "role": "owner", "password": "do-not-reflect"},
        {"login": "new_user_without_password", "display_name": "Invalid", "role": "admin"},
    ]}
    file.write_text(json.dumps(invalid), encoding="utf-8")
    result = await asyncio.to_thread(seed_cli, file, root)
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "auth_seed_failed"
    assert "do-not-reflect" not in result.stderr + result.stdout
    assert os.environ["PRESENTATION_TEST_DATABASE_URL"] not in result.stderr + result.stdout
    assert await pool.fetchval("SELECT display_name FROM public.presentation_auth_users WHERE root_workspace_id=$1 AND login='owner'", root) == OWNER_NAME


@pytest.mark.asyncio
async def test_workspace_delete_cascades_auth_and_migration_is_repeatable(users, auth_api, database):
    pool, root = database
    await login(auth_api)
    await migrate(pool)
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_auth_sessions WHERE root_workspace_id=$1", root) == 1
    await pool.execute("DELETE FROM public.presentation_workspaces WHERE workspace_id=$1", root)
    for table in ("users", "sessions", "accounts"):
        assert await pool.fetchval(f"SELECT count(*) FROM public.presentation_auth_{table} WHERE root_workspace_id=$1", root) == 0
    assert (await auth_api.get(AUTH + "/session")).status_code == 401


@pytest.mark.asyncio
async def test_password_reset_cannot_race_a_switch_into_a_revoked_remembered_account(users, auth_api, database, monkeypatch):
    from presentation_api.auth import AccountSeed, PresentationAuth

    pool, root = database
    await login(auth_api, "anna")
    await login(auth_api, "owner")
    reset = switch = None

    async def wait_for_blocked(count):
        async def poll():
            while await pool.fetchval("""
                SELECT count(*) FROM pg_stat_activity
                WHERE datname=current_database() AND wait_event_type='Lock'
                    AND query LIKE '%presentation_%'
                    AND pid <> pg_backend_pid()
            """) < count:
                await asyncio.sleep(0.01)
        await asyncio.wait_for(poll(), timeout=5)

    try:
        async with auth_client(root, monkeypatch) as other:
            assert (await login(other, "anna")).status_code == 200
            digest = hashlib.sha256(other.cookies[COOKIE].encode("ascii")).hexdigest()
            async with pool.acquire() as connection, connection.transaction():
                # Pause the reset at another session, after it locks Anna's user.
                await connection.fetchval("SELECT id FROM public.presentation_auth_sessions WHERE token_hash=$1 FOR UPDATE", digest)
                reset = asyncio.create_task(PresentationAuth(pool, root).seed_users(AccountSeed.model_validate({"accounts": [{
                    "login": "anna", "display_name": ANNA_NAME, "role": "admin", "password": "synthetic-new-password",
                }]})))
                await wait_for_blocked(1)
                switch = asyncio.create_task(auth_api.post(AUTH + "/switch", json={"user_id": users["anna"]["id"]}))
                await wait_for_blocked(2)
            result, switched = await asyncio.wait_for(asyncio.gather(reset, switch), timeout=5)
            assert result == {"seeded": 1}
            assert switched.status_code == 403
            assert (await auth_api.get(AUTH + "/session")).json() == {"user": users["owner"]}
            assert (await auth_api.get(AUTH + "/accounts")).json() == {
                "items": [users["owner"]], "active_user_id": users["owner"]["id"],
            }
    finally:
        tasks = [task for task in (reset, switch) if task is not None]
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_remembered_accounts_are_private_to_each_browser_session(users, auth_api, database, monkeypatch):
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}
    assert (await login(auth_api)).status_code == 200
    async with auth_client(database[1], monkeypatch) as other:
        assert (await other.get(AUTH + "/accounts")).json() == {"items": [], "active_user_id": None}
        assert (await login(other, "anna")).status_code == 200
        assert (await other.get(AUTH + "/accounts")).json() == {"items": [users["anna"]], "active_user_id": users["anna"]["id"]}
        assert (await other.post(AUTH + "/switch", json={"user_id": users["owner"]["id"]})).status_code == 403
    assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [users["owner"]], "active_user_id": users["owner"]["id"]}


@pytest.mark.asyncio
async def test_invalid_tokens_fail_closed_and_logout_invalidates_replay(users, auth_api):
    for token in ("invalid", "x" * 43, ""):
        headers = {"cookie": f"{COOKIE}={token}"}
        assert (await auth_api.get(AUTH + "/session", headers=headers)).status_code == 401
        assert (await auth_api.get(BASE + "/stores", headers=headers)).status_code == 401
        assert (await auth_api.get(AUTH + "/accounts", headers=headers)).json() == {"items": [], "active_user_id": None}
    assert (await login(auth_api)).status_code == 200
    old_token = auth_api.cookies[COOKIE]
    assert (await auth_api.post(AUTH + "/logout", json={})).status_code == 200
    assert (await auth_api.get(AUTH + "/session", headers={"cookie": f"{COOKIE}={old_token}"})).status_code == 401


@pytest.mark.asyncio
async def test_login_database_failure_rolls_back_rotation_and_does_not_acknowledge_changes(users, auth_api, database):
    pool, root = database
    assert (await login(auth_api)).status_code == 200
    token = auth_api.cookies[COOKIE]
    trigger = "test_auth_" + uuid4().hex
    await pool.execute(f"""
        CREATE FUNCTION public.{trigger}_fn() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'synthetic secret detail'; END $$
    """)
    try:
        await pool.execute(f"""
            CREATE TRIGGER {trigger} BEFORE INSERT ON public.presentation_auth_accounts
            FOR EACH ROW WHEN (NEW.root_workspace_id = '{root}')
            EXECUTE FUNCTION public.{trigger}_fn()
        """)
        response = await login(auth_api, "anna")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"
        assert "synthetic secret detail" not in response.text
        assert "set-cookie" not in response.headers
        assert auth_api.cookies[COOKIE] == token
        assert (await auth_api.get(AUTH + "/session")).json() == {"user": users["owner"]}
        assert (await auth_api.get(AUTH + "/accounts")).json() == {"items": [users["owner"]], "active_user_id": users["owner"]["id"]}
    finally:
        await pool.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.presentation_auth_accounts")
        await pool.execute(f"DROP FUNCTION public.{trigger}_fn()")


@pytest.mark.asyncio
async def test_seed_cli_requires_existing_root_and_rejects_bad_credentials_without_side_effects(database, tmp_path):
    pool, root = database
    file = tmp_path / "synthetic-accounts.json"
    file.write_text(json.dumps(accounts_document()), encoding="utf-8")
    assert (await asyncio.to_thread(seed_cli, file, root)).returncode == 1
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_workspaces WHERE workspace_id=$1", root) == 0
    await PresentationStore(pool, root).seed(SeedDocument.model_validate(seed_document()))
    for changes in ({"role": "superuser"}, {"password": None}, {"password": ""}, {"login": "bad login"}):
        account = {**accounts_document()["accounts"][0], **changes}
        file.write_text(json.dumps({"accounts": [account]}), encoding="utf-8")
        result = await asyncio.to_thread(seed_cli, file, root)
        assert result.returncode == 1
        assert json.loads(result.stderr)["error"]["code"] == "auth_seed_failed"
        assert PASSWORD not in result.stderr + result.stdout
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_auth_users WHERE root_workspace_id=$1", root) == 0

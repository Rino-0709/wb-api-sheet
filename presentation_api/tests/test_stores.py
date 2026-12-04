import asyncio
from copy import deepcopy
from decimal import Decimal
import json

import asyncpg
import pytest
import pytest_asyncio

from presentation_api.models import SeedDocument
from presentation_api.store import PresentationStore
from presentation_api.tests.fixtures import seed_document
from presentation_api.tests.test_cli import cli, environment
from presentation_api.tests.test_postgres import BOOTSTRAP, COMMIT, commit_body
from presentation_api.tests.test_refresh import preserved_rows

pytestmark = pytest.mark.asyncio
STORES = "/api/presentation/v1/stores"


async def register(root, public_id, workspace, name):
    return await asyncio.to_thread(cli, [
        "register-store", "--root", root, "--store", public_id,
        "--workspace", workspace, "--name", name,
    ], environment(root + "_not_the_root"))


@pytest_asyncio.fixture
async def workspaces(database, store):
    pool, root = database
    result = {"root": store}
    for suffix in ("linen", "travel", "hidden", "other_root"):
        result[suffix] = PresentationStore(pool, root + "_" + suffix)
    try:
        for key, target in result.items():
            document = seed_document()
            document["modules"]["settings"] = {"owner": key}
            document["read_models"] = {"report": key}
            await target.seed(SeedDocument.model_validate(document))
        yield result
    finally:
        await pool.execute(
            "DELETE FROM public.presentation_workspaces WHERE workspace_id=ANY($1::text[])",
            [target.workspace_id for target in result.values() if target is not store],
        )


@pytest_asyncio.fixture
async def registered(workspaces):
    root = workspaces["root"].workspace_id
    for public_id, target, name in (
        (root, "root", "\u0413\u043e\u0440\u043e\u0434\u0441\u043a\u043e\u0439 \u0441\u0442\u0438\u043b\u044c"),
        ("showcase_linen", "linen", "\u041b\u0451\u043d \u0438 \u0444\u043e\u0440\u043c\u0430"),
        ("showcase_travel", "travel", "\u0412 \u0434\u043e\u0440\u043e\u0433\u0443"),
    ):
        result = await register(root, public_id, workspaces[target].workspace_id, name)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"registered": True, "id": public_id}
    return workspaces


async def test_empty_registry_falls_back_to_root_without_seeding(database, api):
    pool, root = database
    response = await api.get(STORES)
    assert response.status_code == 200
    assert response.json() == {"default_id": root, "items": [{"id": root, "name": root}]}
    assert await pool.fetchval(
        "SELECT count(*) FROM public.presentation_workspaces WHERE workspace_id=$1", root,
    ) == 0


async def test_unregistered_selectors_never_fall_back_to_root(workspaces, api):
    before = await workspaces["root"].bootstrap()
    for public_id in ("missing", "", "../hidden", "' OR 1=1 --", "x\x00", workspaces["hidden"].workspace_id):
        for method, path, kwargs in (("GET", BOOTSTRAP, {}), ("POST", COMMIT, {"json": commit_body()})):
            response = await api.request(method, path, params={"store": public_id}, **kwargs)
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "store_not_found"
    assert await workspaces["root"].bootstrap() == before


async def test_root_is_explicitly_selectable_without_registry(workspaces, api):
    root = workspaces["root"]
    assert (await api.get(BOOTSTRAP, params={"store": root.workspace_id})).json() == await root.bootstrap()
    response = await api.post(COMMIT, params={"store": root.workspace_id}, json=commit_body())
    assert response.json() == {"revision": 2}


async def test_listing_and_selection_are_scoped_to_root(registered, api):
    root = registered["root"].workspace_id
    other = registered["other_root"].workspace_id
    assert (await register(other, "private", registered["hidden"].workspace_id, "Private")).returncode == 0
    assert (await register(other, "showcase_linen", registered["hidden"].workspace_id, "Other linen")).returncode == 0
    response = await api.get(STORES)
    assert response.status_code == 200
    assert response.json() == {"default_id": root, "items": [
        {"id": root, "name": "\u0413\u043e\u0440\u043e\u0434\u0441\u043a\u043e\u0439 \u0441\u0442\u0438\u043b\u044c"},
        {"id": "showcase_linen", "name": "\u041b\u0451\u043d \u0438 \u0444\u043e\u0440\u043c\u0430"},
        {"id": "showcase_travel", "name": "\u0412 \u0434\u043e\u0440\u043e\u0433\u0443"},
    ]}
    for public_id, key in ((root, "root"), ("showcase_linen", "linen"), ("showcase_travel", "travel")):
        response = await api.get(BOOTSTRAP, params={"store": public_id})
        assert response.status_code == 200
        assert response.json() == await registered[key].bootstrap()
    assert (await api.get(BOOTSTRAP)).json() == await registered["root"].bootstrap()
    for public_id in ("private", other, registered["linen"].workspace_id):
        assert (await api.get(BOOTSTRAP, params={"store": public_id})).status_code == 404
        assert (await api.post(COMMIT, params={"store": public_id}, json=commit_body())).status_code == 404


async def test_duplicate_store_selectors_fail_closed(workspaces, api):
    root = workspaces["root"].workspace_id
    params = [("store", root), ("store", "missing")]
    assert (await api.get(BOOTSTRAP, params=params)).status_code == 404
    assert (await api.post(COMMIT, params=params, json=commit_body())).status_code == 404
    assert (await workspaces["root"].bootstrap())["revision"] == 1


async def test_scoped_commits_preserve_other_workspaces_projections_and_receipts(database, registered, api):
    pool, _ = database
    snapshots = {key: await target.bootstrap() for key, target in registered.items()}
    rows = {key: await preserved_rows(pool, target.workspace_id) for key, target in registered.items()}
    manual = deepcopy(snapshots["linen"]["modules"]["manual"])
    manual["variants"][0]["cost"] = "12.34"
    body = commit_body(modules={"manual": manual, "finance": {"store": "linen"}})
    params = {"store": "showcase_linen"}
    assert (await api.post(COMMIT, params=params, json=body)).json() == {"revision": 2}
    assert (await api.post(COMMIT, params=params, json=body)).json() == {"revision": 2}
    assert (await api.post(COMMIT, params=params, json=commit_body())).status_code == 409
    assert (await api.post(COMMIT, params=params, json={**body, "modules": {"settings": {}}})).status_code == 409
    for key in ("root", "travel", "hidden", "other_root"):
        assert await registered[key].bootstrap() == snapshots[key]
        assert await preserved_rows(pool, registered[key].workspace_id) == rows[key]
    assert await pool.fetchval(
        "SELECT cost FROM public.presentation_variants WHERE workspace_id=$1 AND variant_id='var_paid'",
        registered["linen"].workspace_id,
    ) == Decimal("12.34")
    assert (await registered["linen"].bootstrap())["read_models"] == snapshots["linen"]["read_models"]
    # The same mutation UUID with a different payload belongs to another workspace.
    travel = {**body, "modules": {"settings": {"store": "travel"}}}
    assert (await api.post(COMMIT, params={"store": "showcase_travel"}, json=travel)).json() == {"revision": 2}
    assert (await api.post(COMMIT, json={**body, "modules": {"settings": {"store": "root"}}})).json() == {"revision": 2}


async def test_scoped_concurrent_cas_has_one_winner_per_store(registered, api):
    for public_id in ("showcase_linen", "showcase_travel"):
        responses = await asyncio.gather(*[
            api.post(COMMIT, params={"store": public_id}, json=commit_body(modules={"settings": {"writer": i}}))
            for i in range(4)
        ])
        assert sorted(response.status_code for response in responses) == [200, 409, 409, 409]
    assert (await registered["root"].bootstrap())["revision"] == 1


async def test_registration_is_idempotent_can_rename_but_never_rebind(database, registered, api):
    pool, root = database
    before = {key: await preserved_rows(pool, target.workspace_id) for key, target in registered.items()}
    for _ in range(2):
        assert (await register(root, "showcase_linen", registered["linen"].workspace_id, "New linen")).returncode == 0
    result = await register(root, "showcase_linen", registered["travel"].workspace_id, "Rebound")
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "management_failed"
    assert (await api.get(STORES)).json()["items"][1] == {"id": "showcase_linen", "name": "New linen"}
    assert (await api.get(BOOTSTRAP, params={"store": "showcase_linen"})).json() == await registered["linen"].bootstrap()
    for key, target in registered.items():
        assert await preserved_rows(pool, target.workspace_id) == before[key]
        assert (await target.bootstrap())["revision"] == 1


async def test_concurrent_registration_cannot_silently_rebind(workspaces, api):
    root = workspaces["root"].workspace_id
    results = await asyncio.gather(*[
        register(root, "race", workspaces[key].workspace_id, key)
        for key in ("linen", "travel")
    ])
    assert sorted(result.returncode for result in results) == [0, 1]
    winner = "linen" if results[0].returncode == 0 else "travel"
    assert (await api.get(BOOTSTRAP, params={"store": "race"})).json() == await workspaces[winner].bootstrap()
    retries = await asyncio.gather(*[
        register(root, "race", workspaces[winner].workspace_id, winner) for _ in range(3)
    ])
    assert all(result.returncode == 0 for result in retries)


@pytest.mark.parametrize("field,value", [
    ("root", "missing"), ("workspace", "missing"), ("store", "bad/id"),
    ("store", ""), ("store", "x" * 129), ("name", ""), ("name", "   "),
])
async def test_registration_rejects_invalid_or_missing_bindings(workspaces, api, field, value):
    args = {"root": workspaces["root"].workspace_id, "public_id": "invalid", "workspace": workspaces["linen"].workspace_id, "name": "Linen"}
    args["public_id" if field == "store" else field] = value
    result = await register(**args)
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "management_failed"
    assert len((await api.get(STORES)).json()["items"]) == 1


async def test_registry_foreign_keys_and_root_reservation(database, workspaces):
    pool, root = database
    statement = """
        INSERT INTO public.presentation_store_registry(root_workspace_id,store_id,workspace_id,name)
        VALUES ($1,$2,$3,$4)
    """
    for owner, target in ((root + "_missing", root), (root, root + "_missing")):
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await pool.execute(statement, owner, "fk", target, "Missing")
    with pytest.raises(asyncpg.CheckViolationError):
        await pool.execute(statement, root, root, workspaces["linen"].workspace_id, "Redirect root")
    assert (await register(root, root, workspaces["linen"].workspace_id, "Redirect root")).returncode == 1
    assert (await register(root, "child", workspaces["linen"].workspace_id, "Child")).returncode == 0
    await pool.execute("DELETE FROM public.presentation_workspaces WHERE workspace_id=$1", workspaces["linen"].workspace_id)
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_store_registry WHERE root_workspace_id=$1", root) == 0
    assert (await register(root, "child", workspaces["travel"].workspace_id, "Child")).returncode == 0
    await pool.execute("DELETE FROM public.presentation_workspaces WHERE workspace_id=$1", root)
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_store_registry WHERE root_workspace_id=$1", root) == 0
    assert (await workspaces["travel"].bootstrap())["revision"] == 1


async def test_bootstrap_negotiates_gzip_without_changing_json(workspaces, api):
    expected = await workspaces["root"].bootstrap()
    compressed = await api.get(BOOTSTRAP, headers={"accept-encoding": "gzip"})
    assert compressed.status_code == 200
    assert compressed.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in compressed.headers["vary"].lower()
    assert compressed.json() == expected
    plain = await api.get(BOOTSTRAP, headers={"accept-encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.json() == expected
    assert int(compressed.headers["content-length"]) < len(plain.content)


async def test_bootstrap_sends_json_document_without_recursive_reencoding(workspaces, api, monkeypatch):
    expected = await workspaces["root"].bootstrap()

    def unexpected_encoder(*args, **kwargs):
        raise AssertionError("Bootstrap already contains JSON-compatible database documents")

    monkeypatch.setattr("fastapi.routing.jsonable_encoder", unexpected_encoder)
    response = await api.get(BOOTSTRAP)
    assert response.status_code == 200
    assert response.json() == expected

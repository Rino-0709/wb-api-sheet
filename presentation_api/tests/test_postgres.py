import asyncio
from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest

from presentation_api.database import migrate
from presentation_api.models import CommitRequest, SeedDocument
from presentation_api.errors import PresentationError
from presentation_api.store import PresentationStore
from presentation_api.tests.fixtures import seed_document

pytestmark = pytest.mark.asyncio
BOOTSTRAP = "/api/presentation/v1/bootstrap"
COMMIT = "/api/presentation/v1/commit"


def commit_body(revision=1, modules=None, mutation_id=None):
    return {
        "expected_revision": revision, "mutation_id": str(mutation_id or uuid4()),
        "modules": modules if modules is not None else {"settings": {"theme": "local"}},
    }


async def test_empty_database_never_silently_seeds(api):
    response = await api.get(BOOTSTRAP)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "workspace_not_seeded"
    assert isinstance(response.json()["error"]["message"], str)
    assert (await api.post(COMMIT, json=commit_body(0))).status_code == 503


async def test_seed_roundtrip_and_insert_only(store, api):
    document = seed_document()
    assert await store.seed(SeedDocument.model_validate(document)) == {"inserted": True, "revision": 1}
    response = (await api.get(BOOTSTRAP)).json()
    assert response == {"schema_version": 1, "revision": 1, **document}
    changed = deepcopy(document)
    changed["modules"]["settings"] = {"overwrite": True}
    changed["read_models"] = {}
    assert await store.seed(SeedDocument.model_validate(changed)) == {"inserted": False, "revision": 1}
    assert (await api.get(BOOTSTRAP)).json() == response


async def test_partial_commit_preserves_other_modules_and_read_models(store, api):
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    body = commit_body(modules={"finance": {"documents": [{"id": "invoice"}]}, "imports": {"jobs": ["done"]}})
    response = await api.post(COMMIT, json=body)
    assert response.status_code == 200
    assert response.json() == {"revision": 2}
    state = (await api.get(BOOTSTRAP)).json()
    assert state["modules"] == {**document["modules"], **body["modules"]}
    assert state["read_models"] == document["read_models"]
    assert state["revision"] == 2


async def test_idempotency_precedes_staleness_but_changed_payload_conflicts(store, api):
    await store.seed(SeedDocument.model_validate(seed_document()))
    body = commit_body()
    assert (await api.post(COMMIT, json=body)).json() == {"revision": 2}
    assert (await api.post(COMMIT, json=commit_body(2))).json() == {"revision": 3}
    assert (await api.post(COMMIT, json=body)).json() == {"revision": 2}
    changed = {**body, "modules": {"settings": {"theme": "different"}}}
    response = await api.post(COMMIT, json=changed)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "mutation_id_reused"
    assert (await api.post(COMMIT, json={**body, "expected_revision": 3})).status_code == 409
    stale = await api.post(COMMIT, json=commit_body(1))
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "revision_conflict"
    assert (await api.get(BOOTSTRAP)).json()["revision"] == 3


async def test_reordered_json_object_keys_are_the_same_request(store, api):
    await store.seed(SeedDocument.model_validate(seed_document()))
    body = commit_body(modules={"settings": {"a": 1, "b": 2}})
    assert (await api.post(COMMIT, json=body)).status_code == 200
    body["modules"]["settings"] = {"b": 2, "a": 1}
    assert (await api.post(COMMIT, json=body)).json() == {"revision": 2}


async def test_concurrent_cas_has_exactly_one_winner(store, api):
    await store.seed(SeedDocument.model_validate(seed_document()))
    responses = await asyncio.gather(*[
        api.post(COMMIT, json=commit_body(modules={"settings": {"writer": i}}))
        for i in range(8)
    ])
    assert sorted(response.status_code for response in responses) == [200] + [409] * 7
    state = (await api.get(BOOTSTRAP)).json()
    assert state["revision"] == 2
    winner = next(i for i, response in enumerate(responses) if response.status_code == 200)
    assert state["modules"]["settings"] == {"writer": winner}


async def test_concurrent_duplicate_commit_increments_once(store, api):
    await store.seed(SeedDocument.model_validate(seed_document()))
    body = commit_body()
    responses = await asyncio.gather(*[api.post(COMMIT, json=body) for _ in range(8)])
    assert all(response.status_code == 200 and response.json() == {"revision": 2} for response in responses)
    assert (await api.get(BOOTSTRAP)).json()["revision"] == 2


async def test_workspace_isolation_and_persistence_across_store_instances(database, store):
    pool, workspace = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    await store.commit(CommitRequest.model_validate(commit_body()))
    restored = await PresentationStore(pool, workspace).bootstrap()
    assert restored["revision"] == 2
    other = PresentationStore(pool, workspace + "_other")
    try:
        await other.seed(SeedDocument.model_validate(seed_document()))
        assert (await other.bootstrap())["revision"] == 1
        assert (await other.bootstrap())["modules"]["settings"] == {}
    finally:
        await pool.execute("DELETE FROM public.presentation_workspaces WHERE workspace_id=$1", workspace + "_other")


async def test_typed_projection_exact_numeric_and_null_zero_history(database, store, api):
    pool, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_cabinets WHERE workspace_id=$1", workspace) == 1
    assert await pool.fetchval("SELECT nm_id FROM public.presentation_products WHERE workspace_id=$1", workspace) == "100001"
    manual = document["modules"]["manual"]
    expected = [("480.00", "0.00"), ("0.00", None), (None, "12345678901234567890.123456789")]
    for revision, (before, after) in enumerate(expected, start=1):
        manual["variants"][0]["cost"] = after
        result = await api.post(COMMIT, json=commit_body(revision, {"manual": deepcopy(manual)}))
        assert result.status_code == 200
        row = await pool.fetchrow("""
            SELECT previous_cost, cost FROM public.presentation_cost_history
            WHERE workspace_id=$1 AND variant_id='var_paid' AND revision=$2
        """, workspace, revision + 1)
        assert row["previous_cost"] == (Decimal(before) if before is not None else None)
        assert row["cost"] == (Decimal(after) if after is not None else None)
    assert await pool.fetchval("""
        SELECT cost FROM public.presentation_variants WHERE workspace_id=$1 AND variant_id='var_paid'
    """, workspace) == Decimal("12345678901234567890.123456789")
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_cost_history WHERE workspace_id=$1", workspace) == 6
    # A manual metadata-only update must not invent cost changes.
    manual["notes"] = [{"text": "retained metadata"}]
    assert (await api.post(COMMIT, json=commit_body(4, {"manual": manual}))).status_code == 200
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_cost_history WHERE workspace_id=$1", workspace) == 6


async def test_variant_removal_retains_history(database, store, api):
    pool, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    document["modules"]["manual"]["variants"].pop(0)
    assert (await api.post(COMMIT, json=commit_body(modules={"manual": document["modules"]["manual"]}))).status_code == 200
    row = await pool.fetchrow("""
        SELECT previous_cost, cost, event FROM public.presentation_cost_history
        WHERE workspace_id=$1 AND variant_id='var_paid' AND revision=2
    """, workspace)
    assert dict(row) == {"previous_cost": Decimal("480.00"), "cost": None, "event": "deleted"}


@pytest.mark.parametrize("invalid", ["NaN", "Infinity", "-0.01", 3.14, True])
async def test_invalid_manual_cost_cannot_change_any_module(store, api, invalid):
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    document["modules"]["manual"]["variants"][0]["cost"] = invalid
    response = await api.post(COMMIT, json=commit_body(modules={
        "manual": document["modules"]["manual"], "finance": {"bad_write": True},
    }))
    assert response.status_code == 422
    assert (await api.get(BOOTSTRAP)).json()["revision"] == 1
    assert (await api.get(BOOTSTRAP)).json()["modules"]["finance"] == {}


async def test_database_failure_rolls_back_documents_revision_history_and_mutation(database, store, api):
    pool, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    # A real PostgreSQL trigger fails after projection work, not a mocked store.
    async with pool.acquire() as connection:
        trigger = "test_" + uuid4().hex
        await connection.execute(f"""
            CREATE FUNCTION public.{trigger}_fn()
            RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
              RAISE EXCEPTION 'synthetic failure, never expose this detail';
            END $$
        """)
        # Trigger name and predicate are test-generated; UUID workspace contains no quotes.
        await connection.execute(f"""
            CREATE TRIGGER {trigger} BEFORE INSERT ON public.presentation_mutations
            FOR EACH ROW WHEN (NEW.workspace_id = '{workspace}')
            EXECUTE FUNCTION public.{trigger}_fn()
        """)
    body = commit_body(modules={"finance": {"documents": [1]}, "manual": document["modules"]["manual"]})
    body["modules"]["manual"]["variants"][0]["cost"] = "13.37"
    try:
        response = await api.post(COMMIT, json=body)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"
        assert "synthetic failure" not in response.text
        state = (await api.get(BOOTSTRAP)).json()
        assert state["revision"] == 1
        assert state["modules"]["finance"] == {}
        assert state["modules"]["manual"]["variants"][0]["cost"] == "480.00"
        assert await pool.fetchval("SELECT count(*) FROM public.presentation_mutations WHERE workspace_id=$1", workspace) == 0
        assert await pool.fetchval("SELECT count(*) FROM public.presentation_cost_history WHERE workspace_id=$1", workspace) == 3
        assert await pool.fetchval("SELECT cost FROM public.presentation_variants WHERE workspace_id=$1 AND variant_id='var_paid'", workspace) == Decimal("480.00")
    finally:
        await pool.execute(f"DROP TRIGGER {trigger} ON public.presentation_mutations")
        await pool.execute(f"DROP FUNCTION public.{trigger}_fn()")
    assert (await api.post(COMMIT, json=body)).json() == {"revision": 2}


async def test_migration_is_versioned_and_repeatable(database):
    pool, _ = database
    await asyncio.gather(migrate(pool), migrate(pool))
    rows = await pool.fetch("SELECT version, checksum FROM public.presentation_schema_versions ORDER BY version")
    assert [row["version"] for row in rows] == [1, 2, 3]
    assert all(len(row["checksum"]) == 64 for row in rows)


async def test_migration_rejects_changed_applied_sql(database, tmp_path, monkeypatch):
    import presentation_api.database as db

    pool, _ = database
    paths = sorted(db.MIGRATIONS.glob("*.sql"))
    for path in paths:
        (tmp_path / path.name).write_bytes(path.read_bytes())
    (tmp_path / paths[0].name).write_bytes(paths[0].read_bytes() + b"\n-- unexpected edit\n")
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    with pytest.raises(RuntimeError, match="checksum"):
        await db.migrate(pool)


async def test_migration_checksum_survives_windows_line_endings(database, tmp_path, monkeypatch):
    import presentation_api.database as db

    pool, _ = database
    for path in db.MIGRATIONS.glob("*.sql"):
        content = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (tmp_path / path.name).write_bytes(content)
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    await db.migrate(pool)


async def test_invalid_seed_rolls_back_workspace_and_projection(database, store):
    pool, workspace = database
    document = seed_document()
    document["modules"]["manual"]["variants"][0]["product_id"] = "missing"
    with pytest.raises(PresentationError):
        await store.seed(SeedDocument.model_validate(document))
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_workspaces WHERE workspace_id=$1", workspace) == 0
    assert await pool.fetchval("SELECT count(*) FROM public.presentation_modules WHERE workspace_id=$1", workspace) == 0


async def test_bootstrap_snapshot_never_mixes_revision_and_modules(store, api):
    await store.seed(SeedDocument.model_validate(seed_document()))

    async def writer():
        for revision in range(1, 21):
            result = await api.post(COMMIT, json=commit_body(revision, {
                "finance": {"version": revision + 1}, "imports": {"version": revision + 1},
            }))
            assert result.status_code == 200

    async def reader():
        for _ in range(40):
            state = (await api.get(BOOTSTRAP)).json()
            finance = state["modules"]["finance"]
            imports = state["modules"]["imports"]
            assert finance == imports
            assert finance.get("version", 1) == state["revision"]

    await asyncio.gather(writer(), reader())


async def test_concurrent_seed_inserts_only_once(store):
    document = SeedDocument.model_validate(seed_document())
    results = await asyncio.gather(*[store.seed(document) for _ in range(6)])
    assert sum(result["inserted"] for result in results) == 1
    assert all(result["revision"] == 1 for result in results)

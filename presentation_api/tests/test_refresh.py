import asyncio
from copy import deepcopy
import json
import os
from uuid import uuid4

import pytest

from presentation_api.models import CommitRequest, SeedDocument
from presentation_api.tests.fixtures import seed_document
from presentation_api.tests.test_cli import ROOT, cli, environment

pytestmark = pytest.mark.asyncio


async def preserved_rows(pool, workspace):
    tables = (
        "modules", "cabinets", "products", "variants", "cost_history", "mutations",
    )
    return {
        table: await pool.fetch(
            f"SELECT * FROM public.presentation_{table} WHERE workspace_id=$1 ORDER BY 1, 2",
            workspace,
        )
        for table in tables
    }


async def refresh_cli(workspace, tmp_path, document, revision=1, backup=None):
    file = tmp_path / (uuid4().hex + "-seed.json")
    file.write_text(json.dumps(document), encoding="utf-8")
    return await asyncio.to_thread(cli, [
        "refresh-read-models", str(file), "--workspace", workspace,
        "--expected-revision", str(revision),
        "--backup-file", str(backup or tmp_path / "bootstrap.json"),
    ], environment(workspace + "_wrong_default"))


async def test_refresh_cli_backs_up_full_bootstrap_and_preserves_all_other_rows(database, store, tmp_path):
    pool, workspace = database
    original = seed_document()
    await store.seed(SeedDocument.model_validate(original))
    modules = deepcopy(original["modules"])
    modules["manual"]["variants"][0]["cost"] = "99.00"
    modules["finance"] = {"documents": [{"id": "saved-invoice"}]}
    modules["imports"] = {"jobs": ["saved-receipt"]}
    request = CommitRequest(expected_revision=1, mutation_id=uuid4(), modules=modules)
    await store.commit(request)
    before = await store.bootstrap()
    rows = await preserved_rows(pool, workspace)
    replacement = seed_document()
    replacement["read_models"] = {"invented_report": {"orders": [10, 20], "total": "30"}}

    result = await refresh_cli(workspace, tmp_path, replacement, revision=2)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"changed": True, "revision": 3}
    assert json.loads((tmp_path / "bootstrap.json").read_text("utf-8")) == before
    assert await store.bootstrap() == {
        **before, "revision": 3, "read_models": replacement["read_models"],
    }
    assert await preserved_rows(pool, workspace) == rows
    assert await store.commit(request) == {"revision": 2}
    # The old insert-only seed must not restore either modules or read models.
    assert await store.seed(SeedDocument.model_validate(original)) == {"inserted": False, "revision": 3}
    assert (await store.bootstrap())["read_models"] == replacement["read_models"]
    output = result.stdout + result.stderr + (tmp_path / "bootstrap.json").read_text("utf-8")
    env = environment(workspace)
    assert env["PRESENTATION_DATABASE_URL"] not in output
    assert env["PRESENTATION_API_KEY"] not in output


async def test_refresh_identical_models_is_noop_with_backup_even_if_input_modules_differ(database, store, tmp_path):
    pool, workspace = database
    original = seed_document()
    original["read_models"] = {"report": {"b": [2, 1], "a": 1e20}}
    await store.seed(SeedDocument.model_validate(original))
    before = await store.bootstrap()
    workspace_row = await pool.fetchrow(
        "SELECT * FROM public.presentation_workspaces WHERE workspace_id=$1", workspace,
    )
    replacement = deepcopy(original)
    replacement["read_models"] = {"report": {"a": 1e20, "b": [2, 1]}}
    replacement["modules"]["settings"] = {"never_apply": True}

    result = await refresh_cli(workspace, tmp_path, replacement)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"changed": False, "revision": 1}
    assert json.loads((tmp_path / "bootstrap.json").read_text("utf-8")) == before
    assert await store.bootstrap() == before
    assert await pool.fetchrow(
        "SELECT * FROM public.presentation_workspaces WHERE workspace_id=$1", workspace,
    ) == workspace_row


@pytest.mark.parametrize("read_models", [
    {"value": True, "values": [1, 2]}, {"value": "1", "values": [1, 2]},
    {"value": 1, "values": [2, 1]}, {},
])
async def test_refresh_compares_complete_models_without_coercing_values(database, store, tmp_path, read_models):
    _, workspace = database
    original = seed_document()
    original["read_models"] = {"value": 1, "values": [1, 2]}
    await store.seed(SeedDocument.model_validate(original))
    replacement = deepcopy(original)
    replacement["read_models"] = read_models
    result = await refresh_cli(workspace, tmp_path, replacement)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"changed": True, "revision": 2}
    assert (await store.bootstrap())["read_models"] == read_models


@pytest.mark.parametrize("changed", [True, False])
async def test_refresh_rejects_stale_revision_before_backup_even_for_noop(database, store, tmp_path, changed):
    _, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    if changed:
        document["read_models"] = {"new": 2}
    result = await refresh_cli(workspace, tmp_path, document, revision=0)
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "management_failed"
    assert not (tmp_path / "bootstrap.json").exists()
    assert await store.bootstrap() == before


async def test_refresh_refuses_unseeded_workspace(database, tmp_path):
    pool, workspace = database
    result = await refresh_cli(workspace, tmp_path, seed_document())
    assert result.returncode == 1
    assert not (tmp_path / "bootstrap.json").exists()
    assert await pool.fetchval(
        "SELECT count(*) FROM public.presentation_workspaces WHERE workspace_id=$1", workspace,
    ) == 0


@pytest.mark.parametrize("changed", [True, False])
async def test_refresh_refuses_existing_backup_without_overwriting_it(database, store, tmp_path, changed):
    _, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    backup = tmp_path / "bootstrap.json"
    backup.write_bytes(b"existing-backup-must-survive")
    if changed:
        document["read_models"] = {"new": 2}
    result = await refresh_cli(workspace, tmp_path, document)
    assert result.returncode == 1
    assert backup.read_bytes() == b"existing-backup-must-survive"
    assert await store.bootstrap() == before


@pytest.mark.parametrize("destination", ["repository", "missing_parent", "directory"])
async def test_refresh_refuses_unsafe_or_unwritable_backup(database, store, tmp_path, destination):
    _, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    paths = {
        "repository": ROOT / "presentation_api" / ("test-backup-" + uuid4().hex + ".json"),
        "missing_parent": tmp_path / "absent" / "bootstrap.json",
        "directory": tmp_path,
    }
    document["read_models"] = {"new": 2}
    result = await refresh_cli(workspace, tmp_path, document, backup=paths[destination])
    assert result.returncode == 1
    assert await store.bootstrap() == before
    if destination != "directory":
        assert not paths[destination].exists()


@pytest.mark.parametrize("invalid", ["schema", "missing_module", "unknown_module", "nonobject_models"])
async def test_refresh_reuses_seed_validation_before_backup(database, store, tmp_path, invalid):
    _, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    document["read_models"] = {"new": 2}
    if invalid == "schema":
        document["schema_version"] = 2
    elif invalid == "missing_module":
        del document["modules"]["finance"]
    elif invalid == "unknown_module":
        document["modules"]["unknown"] = {}
    else:
        document["read_models"] = []
    result = await refresh_cli(workspace, tmp_path, document)
    assert result.returncode == 1
    assert not (tmp_path / "bootstrap.json").exists()
    assert await store.bootstrap() == before


@pytest.mark.parametrize("missing", ["--workspace", "--expected-revision", "--backup-file"])
async def test_refresh_requires_explicit_safety_options(database, tmp_path, missing):
    _, workspace = database
    args = ["refresh-read-models", str(tmp_path / "seed.json")]
    for option, value in (
        ("--workspace", workspace), ("--expected-revision", "1"),
        ("--backup-file", str(tmp_path / "bootstrap.json")),
    ):
        if option != missing:
            args.extend([option, value])
    result = await asyncio.to_thread(cli, args, environment(workspace))
    assert result.returncode == 2
    assert "required" in result.stderr and missing in result.stderr


async def test_concurrent_cli_refreshes_have_one_cas_winner_and_one_backup(database, store, tmp_path):
    _, workspace = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    before = await store.bootstrap()
    documents = [{**seed_document(), "read_models": {"winner": i}} for i in range(3)]
    backups = [tmp_path / f"backup-{i}.json" for i in range(3)]
    results = await asyncio.gather(*[
        refresh_cli(workspace, tmp_path, document, backup=backup)
        for document, backup in zip(documents, backups)
    ])
    assert sorted(result.returncode for result in results) == [0, 1, 1]
    winner = next(i for i, result in enumerate(results) if result.returncode == 0)
    assert [backup.exists() for backup in backups] == [i == winner for i in range(3)]
    assert json.loads(backups[winner].read_text("utf-8")) == before
    assert await store.bootstrap() == {
        **before, "revision": 2, "read_models": {"winner": winner},
    }


@pytest.mark.parametrize("revision", ["-1", "9007199254740991", "true", "1.5"])
async def test_refresh_rejects_invalid_revision_without_backup(database, store, tmp_path, revision):
    _, workspace = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    before = await store.bootstrap()
    result = await refresh_cli(workspace, tmp_path, seed_document(), revision=revision)
    assert result.returncode != 0
    assert not (tmp_path / "bootstrap.json").exists()
    assert await store.bootstrap() == before


async def test_refresh_fsync_failure_leaves_database_unchanged(database, store, tmp_path, monkeypatch):
    pool, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    rows = await preserved_rows(pool, workspace)
    document["read_models"] = {"new": 2}

    def disk_failure(_):
        raise OSError("synthetic disk flush failure")

    # Inject only the OS flush failure, keeping the real file and DB transaction.
    monkeypatch.setattr(os, "fsync", disk_failure)
    with pytest.raises(OSError, match="flush failure"):
        await store.refresh_read_models(
            SeedDocument.model_validate(document), 1, tmp_path / "bootstrap.json",
        )
    assert await store.bootstrap() == before
    assert await preserved_rows(pool, workspace) == rows


async def test_refresh_db_update_failure_retains_preupdate_backup_and_rolls_back(database, store, tmp_path):
    pool, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    rows = await preserved_rows(pool, workspace)
    document["read_models"] = {"new": 2}
    trigger = "test_refresh_" + uuid4().hex
    await pool.execute(f"""
        CREATE FUNCTION public.{trigger}_fn() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'synthetic confidential database error'; END $$
    """)
    try:
        await pool.execute(f"""
            CREATE TRIGGER {trigger} BEFORE UPDATE ON public.presentation_workspaces
            FOR EACH ROW WHEN (NEW.workspace_id = '{workspace}')
            EXECUTE FUNCTION public.{trigger}_fn()
        """)
        result = await refresh_cli(workspace, tmp_path, document)
        assert result.returncode == 1
        assert json.loads(result.stderr)["error"]["code"] == "management_failed"
        assert "confidential" not in result.stderr
        assert json.loads((tmp_path / "bootstrap.json").read_text("utf-8")) == before
        assert await store.bootstrap() == before
        assert await preserved_rows(pool, workspace) == rows
    finally:
        await pool.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.presentation_workspaces")
        await pool.execute(f"DROP FUNCTION public.{trigger}_fn()")


async def test_refresh_racing_module_commit_uses_same_cas_lock(database, store, tmp_path):
    from presentation_api.errors import PresentationError

    _, workspace = database
    document = seed_document()
    await store.seed(SeedDocument.model_validate(document))
    before = await store.bootstrap()
    document["read_models"] = {"new": 2}
    request = CommitRequest(
        expected_revision=1, mutation_id=uuid4(), modules={"finance": {"saved": True}},
    )
    backup = tmp_path / "bootstrap.json"
    refresh, commit = await asyncio.gather(
        store.refresh_read_models(SeedDocument.model_validate(document), 1, backup),
        store.commit(request), return_exceptions=True,
    )
    state = await store.bootstrap()
    assert state["revision"] == 2
    if isinstance(refresh, PresentationError):
        assert refresh.code == "revision_conflict"
        assert commit == {"revision": 2}
        assert not backup.exists()
        assert state["read_models"] == before["read_models"]
        assert state["modules"]["finance"] == {"saved": True}
    else:
        assert refresh == {"changed": True, "revision": 2}
        assert isinstance(commit, PresentationError) and commit.code == "revision_conflict"
        assert json.loads(backup.read_text("utf-8")) == before
        assert state["read_models"] == document["read_models"]
        assert state["modules"] == before["modules"]

import asyncio
import json

from fastapi.testclient import TestClient
import pytest

from presentation_api.app import create_app
from presentation_api.config import Settings
from presentation_api.models import SeedDocument
from presentation_api.tests.fixtures import seed_document
from presentation_api.tests.test_cli import cli, environment


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["seed", "refresh-read-models"])
async def test_cli_accepts_read_models_above_http_limit_up_to_32_mib(database, store, api, tmp_path, command):
    _, workspace = database
    if command == "refresh-read-models":
        await store.seed(SeedDocument.model_validate(seed_document()))
    document = seed_document()
    document["read_models"] = {"large_report": "x" * (12 * 1024 * 1024)}
    raw = json.dumps(document).encode("utf-8")
    file = tmp_path / "large-seed.json"
    # Exact inclusive CLI boundary, with a genuine JSON value above the HTTP cap.
    file.write_bytes(raw + b" " * (32 * 1024 * 1024 - len(raw)))
    args = [command, str(file), "--workspace", workspace]
    if command == "refresh-read-models":
        args += ["--expected-revision", "1", "--backup-file", str(tmp_path / "backup.json")]
    result = await asyncio.to_thread(cli, args, environment(workspace))
    assert result.returncode == 0, result.stderr
    state = await store.bootstrap()
    assert state["read_models"] == document["read_models"]
    assert state["revision"] == (2 if command == "refresh-read-models" else 1)
    response = await api.get("/api/presentation/v1/bootstrap", headers={"accept-encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert response.json() == state


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["seed", "refresh-read-models"])
async def test_cli_rejects_files_over_32_mib_without_changing_workspace(database, store, tmp_path, command):
    _, workspace = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    before = await store.bootstrap()
    file = tmp_path / "oversize.json"
    raw = json.dumps(seed_document()).encode("utf-8")
    file.write_bytes(raw + b" " * (32 * 1024 * 1024 + 1 - len(raw)))
    args = [command, str(file), "--workspace", workspace]
    backup = tmp_path / "backup.json"
    if command == "refresh-read-models":
        args += ["--expected-revision", "1", "--backup-file", str(backup)]
    result = await asyncio.to_thread(cli, args, environment(workspace))
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "management_failed"
    assert not backup.exists()
    assert await store.bootstrap() == before


def test_http_mutation_budget_stays_at_8_mib_without_database_access():
    client = TestClient(create_app(Settings(
        database_url="postgresql://localhost/primeseller_presentation_test",
        api_key="synthetic-test-key",
    )))
    headers = {"x-presentation-key": "synthetic-test-key", "content-type": "application/json"}
    for suffix in ("", "?store=showcase_linen"):
        response = client.post("/api/presentation/v1/commit" + suffix, content=b"x" * (8 * 1024 * 1024 + 1), headers=headers)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "body_too_large"

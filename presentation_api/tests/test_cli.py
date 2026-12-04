import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import pytest

from presentation_api.models import SeedDocument
from presentation_api.tests.fixtures import seed_document

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def environment(workspace):
    return {
        **os.environ,
        "PRESENTATION_DATABASE_URL": os.environ["PRESENTATION_TEST_DATABASE_URL"],
        "PRESENTATION_API_KEY": "synthetic-local-test-key",
        "PRESENTATION_WORKSPACE_ID": workspace,
    }


def cli(args, env):
    return subprocess.run(
        [sys.executable, "-m", "presentation_api.manage", *args],
        env=env, cwd=ROOT, capture_output=True, text=True, timeout=30,
        creationflags=NO_WINDOW,
    )


@pytest.mark.asyncio
async def test_real_cli_migrates_and_seeds_without_overwriting(database, store, tmp_path):
    _, workspace = database
    file = tmp_path / "seed.json"
    file.write_text(json.dumps(seed_document()), encoding="utf-8")
    env = environment(workspace)
    result = await asyncio.to_thread(cli, ["migrate"], env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"status": "migrated"}
    result = await asyncio.to_thread(cli, ["seed", str(file)], env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"inserted": True, "revision": 1}
    changed = seed_document()
    changed["modules"]["settings"] = {"overwritten": True}
    file.write_text(json.dumps(changed), encoding="utf-8")
    result = await asyncio.to_thread(cli, ["seed", str(file)], env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"inserted": False, "revision": 1}
    assert (await store.bootstrap())["modules"]["settings"] == {}


@pytest.mark.asyncio
async def test_cli_failure_does_not_echo_database_url_or_seed_contents(database, tmp_path):
    _, workspace = database
    file = tmp_path / "invalid.json"
    file.write_text('{"secret":"must-not-echo"}', encoding="utf-8")
    result = await asyncio.to_thread(cli, ["seed", str(file)], environment(workspace))
    assert result.returncode == 1
    assert json.loads(result.stderr)["error"]["code"] == "management_failed"
    assert "must-not-echo" not in result.stderr
    assert os.environ["PRESENTATION_TEST_DATABASE_URL"] not in result.stderr


def live_server_roundtrip(workspace):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = environment(workspace)
    url = f"http://127.0.0.1:{port}"
    command = [
        sys.executable, "-m", "uvicorn", "presentation_api.app:create_app", "--factory",
        "--host", "127.0.0.1", "--port", str(port), "--no-proxy-headers", "--log-level", "error",
    ]
    for run in range(2):
        process = subprocess.Popen(
            command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        try:
            with httpx.Client(base_url=url, trust_env=False, timeout=2) as client:
                deadline = time.monotonic() + 20
                while True:
                    assert process.poll() is None, "Test API process exited before readiness"
                    try:
                        response = client.get("/api/presentation/v1/health")
                        if response.status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if time.monotonic() >= deadline:
                        pytest.fail("Test API did not become ready")
                    time.sleep(0.05)
                assert client.get("/api/presentation/v1/bootstrap").status_code == 401
                headers = {"x-presentation-key": env["PRESENTATION_API_KEY"]}
                state = client.get("/api/presentation/v1/bootstrap", headers=headers).json()
                if run == 0:
                    assert state["revision"] == 1
                    result = client.post("/api/presentation/v1/commit", headers=headers, json={
                        "expected_revision": 1,
                        "mutation_id": "7895de8f-a3ae-4f59-b416-43759dd49de6",
                        "modules": {"settings": {"survives_restart": True}},
                    })
                    assert result.json() == {"revision": 2}
                else:
                    assert state["revision"] == 2
                    assert state["modules"]["settings"] == {"survives_restart": True}
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.mark.asyncio
async def test_http_restart_persists_committed_state(database, store):
    _, workspace = database
    await store.seed(SeedDocument.model_validate(seed_document()))
    await asyncio.to_thread(live_server_roundtrip, workspace)

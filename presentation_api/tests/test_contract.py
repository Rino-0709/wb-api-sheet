from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from presentation_api.app import create_app
from presentation_api.config import Settings, validate_database_url
from presentation_api.models import CommitRequest, SeedDocument
from presentation_api.tests.fixtures import seed_document


@pytest.mark.parametrize("url", [
    "postgresql://localhost/primeseller_presentation",
    "postgresql://127.0.0.1:5433/primeseller_presentation_test",
    "postgres://[::1]/primeseller_presentation",
])
def test_only_local_dedicated_database_is_accepted(url):
    assert validate_database_url(url)


@pytest.mark.parametrize("url", [
    "postgresql://example.com/primeseller_presentation",
    "postgresql://192.168.1.2/primeseller_presentation",
    "postgresql://localhost/postgres",
    "postgresql://localhost/existing_worker_db",
    "postgresql://localhost/primeseller_presentation?host=example.com",
    "postgresql://localhost/primeseller_presentation?database=postgres",
    "postgresql:///primeseller_presentation",
    "postgresql://localhost:0/primeseller_presentation",
    "postgresql://localhost:invalid/primeseller_presentation",
    "postgresql://localhost/primeseller_presentation#fragment",
    "sqlite:///primeseller_presentation",
])
def test_unsafe_database_configuration_is_rejected_without_echoing_url(url):
    with pytest.raises(ValueError) as error:
        validate_database_url(url)
    assert url not in str(error.value)


def test_test_configuration_cannot_target_presentation_database():
    with pytest.raises(ValueError):
        validate_database_url(
            "postgresql://localhost/primeseller_presentation", test_only=True
        )


def test_config_requires_external_key_and_does_not_repr_secrets(monkeypatch):
    monkeypatch.setenv("PRESENTATION_DATABASE_URL", "postgresql://localhost/primeseller_presentation")
    monkeypatch.delenv("PRESENTATION_API_KEY", raising=False)
    with pytest.raises(ValueError):
        Settings.from_env()
    monkeypatch.setenv("PRESENTATION_API_KEY", "synthetic-local-test-key")
    settings = Settings.from_env()
    assert settings.workspace_id == "default"
    assert "synthetic-local-test-key" not in repr(settings)
    assert "postgresql://" not in repr(settings)


def request_body(**changes):
    return {"expected_revision": 1, "mutation_id": str(uuid4()), "modules": {"settings": {}}, **changes}


@pytest.mark.parametrize("changes", [
    {"expected_revision": -1}, {"expected_revision": True},
    {"expected_revision": "1"}, {"expected_revision": 1.5},
    {"mutation_id": "not-a-uuid"}, {"modules": {}},
    {"modules": {"unknown": {}}}, {"modules": {"settings": []}},
    {"modules": {"settings": {"bad": float("nan")}}},
    {"modules": {"settings": {"bad": "\x00"}}},
    {"schema_version": 2},
])
def test_invalid_commit_contract_is_rejected(changes):
    with pytest.raises(ValidationError):
        CommitRequest.model_validate(request_body(**changes))


def test_full_seed_required_but_partial_commit_supported():
    assert CommitRequest.model_validate(request_body()).modules == {"settings": {}}
    assert len(SeedDocument.model_validate(seed_document()).modules) == 11
    with pytest.raises(ValidationError):
        SeedDocument.model_validate({"modules": {"settings": {}}})


@pytest.fixture
def client():
    settings = Settings(
        database_url="postgresql://localhost/primeseller_presentation_test",
        api_key="synthetic-local-test-key",
        max_body_bytes=256,
    )
    # No lifespan: security failures and liveness must not touch a database.
    return TestClient(create_app(settings))


@pytest.mark.parametrize("headers", [{}, {"x-presentation-key": "wrong"}])
def test_api_requires_key_before_parsing_body(client, headers):
    response = client.post("/api/presentation/v1/commit", content="broken", headers=headers)
    assert response.status_code == 401
    assert "synthetic-local-test-key" not in response.text


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/presentation/v1/stores"),
    ("GET", "/api/presentation/v1/bootstrap?store=showcase_linen"),
    ("POST", "/api/presentation/v1/commit?store=showcase_travel"),
])
def test_store_selection_keeps_auth_before_database_access(client, method, path):
    response = client.request(method, path, headers={"accept-encoding": "gzip"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_health_has_no_secrets_or_connection_details(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert client.get("/api/presentation/v1/health").json() == {"status": "ok"}


@pytest.mark.parametrize("host", ["evil.example", "localhost.evil.example", "192.168.1.2"])
def test_untrusted_host_is_rejected(client, host):
    assert client.get("/health", headers={"host": host}).status_code == 400


@pytest.mark.parametrize("host", ["localhost:8100", "127.0.0.1:8100", "[::1]:8100", "testserver"])
def test_loopback_host_is_accepted(client, host):
    assert client.get("/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://localhost:9999"])
def test_untrusted_origin_is_rejected_even_with_key(client, origin):
    response = client.get("/health", headers={"origin": origin, "x-presentation-key": "synthetic-local-test-key"})
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5175", "http://127.0.0.1:5173"])
def test_cors_only_allows_local_frontend(client, origin):
    response = client.options("/api/presentation/v1/commit", headers={
        "origin": origin, "access-control-request-method": "POST",
        "access-control-request-headers": "content-type,x-presentation-key",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_body_limit_applies_to_content_length_and_chunked_body(client):
    headers = {"x-presentation-key": "synthetic-local-test-key", "content-type": "application/json"}
    assert client.post("/api/presentation/v1/commit", content=b"x" * 257, headers=headers).status_code == 413
    assert client.post("/api/presentation/v1/commit", content=iter([b"x" * 128] * 3), headers=headers).status_code == 413


def test_extreme_content_length_is_rejected_without_integer_conversion_failure(client):
    response = client.post("/api/presentation/v1/commit", content=b"", headers={
        "x-presentation-key": "synthetic-local-test-key", "content-length": "9" * 5000,
    })
    assert response.status_code == 413


@pytest.mark.parametrize("body", [
    "{broken", '{"expected_revision":1,"expected_revision":2}',
    '{"modules":{"settings":{"value":NaN}}}',
])
def test_malformed_or_ambiguous_json_is_safe_422(client, body):
    response = client.post("/api/presentation/v1/commit", content=body, headers={
        "x-presentation-key": "synthetic-local-test-key", "content-type": "application/json",
    })
    assert response.status_code == 422


def test_validation_error_does_not_reflect_input(client):
    response = client.post("/api/presentation/v1/commit", json={"secret": "do-not-reflect"}, headers={
        "x-presentation-key": "synthetic-local-test-key",
    })
    assert response.status_code == 422
    assert "do-not-reflect" not in response.text


def test_unexpected_failure_has_sanitized_json_envelope(client):
    # Omitting lifespan deliberately leaves the store unavailable and exercises
    # the unexpected-error boundary without a fake database or a production hook.
    failed = TestClient(client.app, raise_server_exceptions=False)
    response = failed.get("/api/presentation/v1/bootstrap", headers={
        "x-presentation-key": "synthetic-local-test-key",
    })
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"error": {
        "code": "internal_error", "message": "The presentation request could not be completed.",
    }}

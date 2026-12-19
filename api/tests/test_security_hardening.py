"""Unit and integration tests for Loop #1 repository and runtime security hardening."""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from main import app
from src.security.auth import get_current_user
from src.security.middleware import RateLimitMiddleware, SecurityHeadersMiddleware
from src.storage.factory import reset_storage_engine
from src.utils.vault import LocalSecureVault, get_vault


@pytest.fixture(autouse=True)
def _force_local_storage(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("STORAGE_MODE", "local")
    reset_storage_engine()
    yield
    reset_storage_engine()


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def test_security_headers_present(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert response.headers["x-xss-protection"] == "0"
    assert "strict-transport-security" not in response.headers


def test_hsts_enabled_on_forwarded_https(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert response.status_code == 200
    assert (
        response.headers.get("strict-transport-security") == "max-age=31536000; includeSubDomains"
    )


def test_cors_allowlist_accepts_localhost_and_rejects_evil(client: TestClient) -> None:
    allowed = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8000"

    blocked = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") is None


def test_rate_limit_middleware_enforces_limit_and_exempts_health() -> None:
    mini = FastAPI()
    limiter = RateLimitMiddleware(mini, general_rpm=2, llm_rpm=1, window_seconds=60.0, enabled=True)
    mini.add_middleware(
        RateLimitMiddleware,
        general_rpm=2,
        llm_rpm=1,
        window_seconds=60.0,
        enabled=True,
    )
    mini.add_middleware(SecurityHeadersMiddleware)
    assert limiter.general_rpm == 2

    @mini.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    @mini.get("/ping")
    def _ping() -> dict[str, str]:
        return {"ok": "yes"}

    @mini.post("/chat")
    def _chat() -> dict[str, str]:
        return {"reply": "hi"}

    with TestClient(mini) as tc:
        # /health is exempt
        for _ in range(5):
            assert tc.get("/health").status_code == 200

        # General route allows 2 requests, 3rd gets 429 with Retry-After and security headers
        assert tc.get("/ping").status_code == 200
        assert tc.get("/ping").status_code == 200
        resp_429 = tc.get("/ping")
        assert resp_429.status_code == 429
        assert int(resp_429.headers["retry-after"]) >= 1
        assert resp_429.headers["x-content-type-options"] == "nosniff"

        # LLM route allows 1 request, 2nd gets 429
        assert tc.post("/chat").status_code == 200
        assert tc.post("/chat").status_code == 429

        # Direct reset() clears bucket state cleanly
        limiter.reset()


def test_get_current_user_constant_time_and_validation() -> None:
    env = {"AUTH_DISABLED": "false", "BIOMETRIC_API_KEY": "super-secret-master-key"}
    with patch.dict(os.environ, env, clear=False):
        assert get_current_user(x_api_key="super-secret-master-key", x_user_id="athlete_1") == (
            "athlete_1"
        )

        with pytest.raises(HTTPException) as exc_401:
            get_current_user(x_api_key=None, x_user_id="athlete_1")
        assert exc_401.value.status_code == 401

        with pytest.raises(HTTPException) as exc_403:
            get_current_user(x_api_key="wrong-key", x_user_id="athlete_1")
        assert exc_403.value.status_code == 403

        for bad_uid in ["../evil", "a/b", "user name", "..", "a" * 129]:
            with pytest.raises(HTTPException) as exc_400:
                get_current_user(x_api_key="super-secret-master-key", x_user_id=bad_uid)
            assert exc_400.value.status_code == 400


@pytest.mark.parametrize("bad_id", ["../evil", "a/b", "..", ".", "", "bad user"])
def test_vault_rejects_path_traversal(tmp_path: Path, bad_id: str) -> None:
    vault = LocalSecureVault(vault_dir=tmp_path)
    with pytest.raises(ValueError, match="Invalid"):
        vault.store_tokens("garmin", bad_id, {"token": "abc"})
    with pytest.raises(ValueError, match="Invalid"):
        vault.retrieve_tokens("garmin", bad_id)
    with pytest.raises(ValueError, match="Invalid"):
        vault.has_tokens("garmin", bad_id)
    with pytest.raises(ValueError, match="Invalid"):
        vault.delete_user_tokens(bad_id)


def test_setup_system_save_encrypts_api_key_no_plaintext(
    client: TestClient, tmp_path: Path
) -> None:
    secret_value = "sk-test-never-write-plaintext-999"
    with (
        patch.dict(
            os.environ,
            {
                "BIOMETRIC_DATA_DIR": str(tmp_path),
                "OLLAMA_API_KEY": "",
                "OPENAI_API_KEY": "",
                "GOOGLE_API_KEY": "",
            },
            clear=False,
        ),
        patch("src.routers.web_ui.get_vault") as mock_get_vault,
    ):
        isolated_vault = LocalSecureVault(vault_dir=tmp_path)
        mock_get_vault.return_value = isolated_vault

        resp = client.post(
            "/setup/system/save",
            json={
                "storage_mode": "local",
                "llm_provider": "openai",
                "llm_model": "gpt-4o-mini",
                "llm_api_key": secret_value,
                "embeddings_provider": "fastembed",
            },
        )
        assert resp.status_code == 200

        cfg_path = tmp_path / "system_config.json"
        assert cfg_path.exists()
        raw_cfg = cfg_path.read_text(encoding="utf-8")
        assert secret_value not in raw_cfg
        parsed = json.loads(raw_cfg)
        for forbidden_key in ("OLLAMA_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
            assert forbidden_key not in parsed

        stored = isolated_vault.retrieve_tokens("llm_api_key", "system")
        assert stored == {"api_key": secret_value}


def test_athlete_status_no_hardcoded_oauth_defaults(client: TestClient) -> None:
    with patch.dict(
        os.environ,
        {"GOOGLE_HEALTH_CLIENT_ID": "", "FITBIT_CLIENT_ID": ""},
        clear=False,
    ):
        os.environ.pop("GOOGLE_HEALTH_CLIENT_ID", None)
        os.environ.pop("FITBIT_CLIENT_ID", None)
        resp = client.get("/athletes/athlete_1/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["google_client_id"] == ""
        assert data["fitbit_client_id"] == ""


def test_input_validation_bounds(client: TestClient) -> None:
    assert client.post("/sync?days_back=0").status_code == 422
    assert client.post("/sync?days_back=999").status_code == 422
    assert client.post("/chat", json={"message": "x" * 8001}).status_code == 422


def test_vault_singleton_smoke() -> None:
    assert get_vault() is not None

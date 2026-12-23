"""Tests for background UI sync status tracking, concurrency guard, and post-sync cache invalidation."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from main import app
from src.routers import web_ui


@pytest.fixture(autouse=True)
def reset_sync_state() -> None:
    with web_ui._sync_lock:
        web_ui._sync_status.clear()
    web_ui._dashboard_cache.clear()


def test_sync_status_defaults_to_idle() -> None:
    with TestClient(app) as tc:
        resp = tc.get("/athletes/fsirio/sync/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["user_id"] == "fsirio"
        assert data["status"] == "idle"


def test_sync_invalidates_cache_after_etl_completes(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    def fake_run_etl(user_id: str, days_back: int = 7) -> list[str]:
        events.append("etl_start")
        # Simulate stale cache populated while ETL is still running
        web_ui._dashboard_cache[user_id] = (time.time(), {"activities": []})
        time.sleep(0.05)
        events.append("etl_done")
        return ["25478731745"]

    monkeypatch.setattr("src.tools.etl_job.run_etl", fake_run_etl)

    with TestClient(app) as tc:
        resp = tc.post("/athletes/fsirio/sync?days_back=7")
        assert resp.status_code == 200
        assert resp.json()["status"] == "started"

        for _ in range(40):
            st = tc.get("/athletes/fsirio/sync/status").json()
            if st["status"] != "running":
                break
            time.sleep(0.02)

    assert events == ["etl_start", "etl_done"]
    assert st["status"] == "completed"
    assert st["synced_activities"] == 1
    assert st["error"] is None
    assert "fsirio" not in web_ui._dashboard_cache


def test_concurrent_sync_returns_already_running(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    calls = 0

    def slow_etl(user_id: str, days_back: int = 7) -> list[str]:
        nonlocal calls
        calls += 1
        release.wait(timeout=2.0)
        return []

    monkeypatch.setattr("src.tools.etl_job.run_etl", slow_etl)

    with TestClient(app) as tc:
        r1 = tc.post("/athletes/fsirio/sync?days_back=7")
        assert r1.json()["status"] == "started"
        r2 = tc.post("/athletes/fsirio/sync?days_back=7")
        assert r2.json()["status"] == "already_running"
        release.set()

        for _ in range(40):
            st = tc.get("/athletes/fsirio/sync/status").json()
            if st["status"] != "running":
                break
            time.sleep(0.02)

    assert calls == 1
    assert st["status"] == "completed"


def test_sync_error_sets_error_status_and_invalidates_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    web_ui._dashboard_cache["fsirio"] = (time.time(), {"stale": True})

    def failing_etl(user_id: str, days_back: int = 7) -> list[str]:
        raise RuntimeError("Garmin 503")

    monkeypatch.setattr("src.tools.etl_job.run_etl", failing_etl)

    with TestClient(app) as tc:
        resp = tc.post("/athletes/fsirio/sync?days_back=7")
        assert resp.status_code == 200

        for _ in range(40):
            st = tc.get("/athletes/fsirio/sync/status").json()
            if st["status"] != "running":
                break
            time.sleep(0.02)

    assert st["status"] == "error"
    assert "Garmin 503" in st["error"]
    assert "fsirio" not in web_ui._dashboard_cache

"""Tests for Loop #9: GCP sleep/gamification parity, FieldFilter, and async FinOps."""

import time
from typing import Any
from unittest.mock import MagicMock, patch

import pandas as pd

from src.storage.gcp_engine import GCPStorageEngine
from src.utils import finops


def test_gcp_daily_physiology_joins_dedup_sleep_and_hrv() -> None:
    engine = GCPStorageEngine(project_id="test_proj", dataset_id="test_ds")
    mock_bq = MagicMock()
    captured_sql: list[str] = []

    def fake_query(sql: str, job_config: Any = None) -> MagicMock:
        captured_sql.append(sql)
        res = MagicMock()
        res.to_dataframe.return_value = pd.DataFrame(
            [
                {
                    "user_id": "fsirio",
                    "date": "2026-12-19",
                    "resting_heart_rate": 61,
                    "hrv_rmssd": 33.0,
                    "hrv_status": "UNBALANCED",
                    "sleep_score": 55,
                    "sleep_duration_seconds": 34092,
                }
            ]
        )
        return res

    mock_bq.query.side_effect = fake_query
    engine._bq = mock_bq

    rows = engine.get_daily_physiology("fsirio", days=14)
    assert len(rows) == 1
    assert rows[0]["sleep_score"] == 55
    assert rows[0]["hrv_status"] == "UNBALANCED"
    assert "sleep_dedup" in captured_sql[0]
    assert "hrv_dedup" in captured_sql[0]
    assert "sleep_history" in captured_sql[0]


def test_gcp_gamification_state_firestore_roundtrip() -> None:
    engine = GCPStorageEngine(project_id="test_proj", dataset_id="test_ds")
    store: dict[str, dict[str, Any]] = {}

    class FakeDoc:
        def __init__(self, doc_id: str) -> None:
            self.doc_id = doc_id

        @property
        def exists(self) -> bool:
            return self.doc_id in store

        def to_dict(self) -> dict[str, Any]:
            return store[self.doc_id]

    class FakeDocRef:
        def __init__(self, doc_id: str) -> None:
            self.doc_id = doc_id

        def get(self) -> FakeDoc:
            return FakeDoc(self.doc_id)

        def set(self, payload: dict[str, Any], merge: bool = False) -> None:
            if merge and self.doc_id in store:
                store[self.doc_id].update(payload)
            else:
                store[self.doc_id] = dict(payload)

    mock_db = MagicMock()
    mock_db.collection.return_value.document.side_effect = FakeDocRef
    engine._db = mock_db

    assert engine.get_gamification_state("fsirio") == {}
    engine.save_gamification_state("fsirio", {"best_streak": 7, "total_xp": 21000})
    loaded = engine.get_gamification_state("fsirio")
    assert loaded["best_streak"] == 7
    assert loaded["total_xp"] == 21000
    assert "updated_at" in loaded


def test_finops_log_llm_call_dispatches_async(monkeypatch: Any) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    called = []

    def slow_insert(row: dict[str, Any]) -> None:
        time.sleep(0.15)
        called.append(row["model"])

    with patch.object(finops, "_insert_finops_row", side_effect=slow_insert):
        t0 = time.perf_counter()
        row = finops.log_llm_call("deepseek-v4.1-flash", 100, 50, 250.0, node_name="analyzer")
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.08  # must return immediately without blocking on BigQuery
        assert row["total_tokens"] == 150
        time.sleep(0.25)
        assert called == ["deepseek-v4.1-flash"]

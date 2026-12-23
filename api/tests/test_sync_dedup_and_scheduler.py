"""Tests for telemetry append deduplication and scheduled ETL auto-sync."""

from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pandas as pd
import pytest

import main
from src.storage.factory import get_storage_engine, reset_storage_engine
from src.tools import etl_job


class TestFilterNewTelemetryRowsLocal:
    @pytest.fixture(autouse=True)
    def local_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        reset_storage_engine()
        monkeypatch.setenv("STORAGE_MODE", "local")
        monkeypatch.setenv("BIOMETRIC_DATA_DIR", str(tmp_path))
        monkeypatch.setenv("LOCAL_DUCKDB_PATH", str(tmp_path / "biometric.duckdb"))
        yield
        reset_storage_engine()

    def test_skips_already_synced_activity_ids_for_same_user(self) -> None:
        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            conn.execute(
                "CREATE TABLE latest_activity_telemetry "
                "(activity_id VARCHAR, user_id VARCHAR, timestamp_ms BIGINT);"
                "INSERT INTO latest_activity_telemetry VALUES ('act_1', 'fsirio', 1000);"
            )
        finally:
            conn.close()

        incoming = pd.DataFrame(
            [
                {"activity_id": "act_1", "timestamp_ms": 1000},
                {"activity_id": "act_1", "timestamp_ms": 2000},
                {"activity_id": "act_2", "timestamp_ms": 3000},
            ]
        )
        filtered = etl_job._filter_new_telemetry_rows(incoming, user_id="fsirio")
        assert filtered["activity_id"].tolist() == ["act_2"]

    def test_keeps_all_rows_when_table_does_not_exist(self) -> None:
        incoming = pd.DataFrame([{"activity_id": "act_99", "timestamp_ms": 1000}])
        filtered = etl_job._filter_new_telemetry_rows(incoming, user_id="fsirio")
        assert len(filtered) == 1


class TestFilterNewTelemetryRowsBigQuery:
    def test_skips_existing_bq_activity_ids(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STORAGE_MODE", "gcp")
        monkeypatch.setattr(etl_job, "PROJECT_ID", "test-proj")
        monkeypatch.setattr(etl_job, "DATASET_NAME", "test_ds")

        row = MagicMock(activity_id="25445463175")
        mock_client = MagicMock()
        mock_client.query.return_value.result.return_value = iter([row])
        monkeypatch.setattr(etl_job.bigquery, "Client", lambda project: mock_client)

        incoming = pd.DataFrame(
            [
                {"activity_id": "25445463175", "hr": 145},
                {"activity_id": "25478731745", "hr": 152},
            ]
        )
        filtered = etl_job._filter_new_telemetry_rows(incoming, user_id="fsirio")
        assert filtered["activity_id"].tolist() == ["25478731745"]

    def test_returns_empty_when_all_activities_already_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_MODE", "gcp")
        monkeypatch.setattr(etl_job, "PROJECT_ID", "test-proj")
        monkeypatch.setattr(etl_job, "DATASET_NAME", "test_ds")

        rows = [MagicMock(activity_id="25445463175"), MagicMock(activity_id="25478731745")]
        mock_client = MagicMock()
        mock_client.query.return_value.result.return_value = iter(rows)
        monkeypatch.setattr(etl_job.bigquery, "Client", lambda project: mock_client)

        incoming = pd.DataFrame(
            [
                {"activity_id": "25445463175", "hr": 145},
                {"activity_id": "25478731745", "hr": 152},
            ]
        )
        filtered = etl_job._filter_new_telemetry_rows(incoming, user_id="fsirio")
        assert filtered.empty

    def test_keeps_rows_when_bq_lookup_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STORAGE_MODE", "gcp")
        monkeypatch.setattr(etl_job, "PROJECT_ID", "test-proj")
        monkeypatch.setattr(etl_job, "DATASET_NAME", "test_ds")

        mock_client = MagicMock()
        mock_client.query.side_effect = RuntimeError("table not found")
        monkeypatch.setattr(etl_job.bigquery, "Client", lambda project: mock_client)

        incoming = pd.DataFrame([{"activity_id": "25478731745", "hr": 152}])
        filtered = etl_job._filter_new_telemetry_rows(incoming, user_id="fsirio")
        assert len(filtered) == 1


class TestScheduledSyncCycle:
    def test_runs_etl_invalidates_cache_then_runs_proactive_analysis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        order: list[tuple[str, object]] = []

        def fake_etl(user_id: str) -> list[str]:
            order.append(("etl", user_id))
            return ["25478731745"]

        def fake_invalidate(user_id: str | None = None) -> None:
            order.append(("invalidate", user_id))

        def fake_proactive(user_id: str, new_activity_ids: list[str] | None = None) -> None:
            order.append(("proactive", (user_id, new_activity_ids)))

        monkeypatch.setattr(main, "run_etl", fake_etl)
        monkeypatch.setattr(main.web_ui, "invalidate_dashboard_cache", fake_invalidate)
        monkeypatch.setattr(main, "run_proactive_analysis", fake_proactive)

        main._run_scheduled_sync_cycle(["fsirio"])

        assert order == [
            ("etl", "fsirio"),
            ("invalidate", "fsirio"),
            ("proactive", ("fsirio", ["25478731745"])),
        ]

    def test_etl_failure_still_invalidates_cache_and_runs_proactive_analysis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        order: list[tuple[str, object]] = []

        def failing_etl(user_id: str) -> list[str]:
            order.append(("etl_fail", user_id))
            raise RuntimeError("Garmin timeout")

        monkeypatch.setattr(main, "run_etl", failing_etl)
        monkeypatch.setattr(
            main.web_ui,
            "invalidate_dashboard_cache",
            lambda user_id=None: order.append(("invalidate", user_id)),
        )
        monkeypatch.setattr(
            main,
            "run_proactive_analysis",
            lambda user_id, new_activity_ids=None: order.append(
                ("proactive", (user_id, new_activity_ids))
            ),
        )

        main._run_scheduled_sync_cycle(["fsirio"])

        assert order == [
            ("etl_fail", "fsirio"),
            ("invalidate", "fsirio"),
            ("proactive", ("fsirio", None)),
        ]

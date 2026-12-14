"""Unit tests for local DuckDB ETL helpers in src.tools.etl_job."""

from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pandas as pd
import pytest

from src.storage.factory import get_storage_engine, reset_storage_engine
from src.tools import etl_job


@pytest.fixture(autouse=True)
def local_storage_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolates local DuckDB/SQLite storage into tmp_path for every test."""
    reset_storage_engine()
    monkeypatch.setenv("STORAGE_MODE", "local")
    monkeypatch.setenv("BIOMETRIC_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOCAL_DUCKDB_PATH", str(tmp_path / "biometric.duckdb"))
    yield tmp_path
    reset_storage_engine()


class TestGetLastSyncDateLocal:
    def test_returns_none_when_table_does_not_exist(self) -> None:
        assert etl_job.get_last_sync_date("non_existent_table", user_id="u1") is None

    def test_returns_max_date_without_user_filter(self, local_storage_env: Path) -> None:
        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            conn.execute(
                "CREATE TABLE sleep_history (date VARCHAR, quality INTEGER);"
                "INSERT INTO sleep_history VALUES ('2026-04-01', 80), ('2026-04-05', 85);"
            )
        finally:
            conn.close()

        result = etl_job.get_last_sync_date("sleep_history")
        assert result == pd.Timestamp("2026-04-05")

    def test_filters_by_user_id_when_column_exists(self) -> None:
        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            conn.execute(
                "CREATE TABLE hrv_history (user_id VARCHAR, date VARCHAR, avg_hrv DOUBLE);"
                "INSERT INTO hrv_history VALUES "
                "('u1', '2026-04-03', 62.0), "
                "('u1', '2026-04-04', 65.0), "
                "('u2', '2026-04-10', 70.0);"
            )
        finally:
            conn.close()

        assert etl_job.get_last_sync_date("hrv_history", user_id="u1") == pd.Timestamp("2026-04-04")
        assert etl_job.get_last_sync_date("hrv_history", user_id="u2") == pd.Timestamp("2026-04-10")
        assert etl_job.get_last_sync_date("hrv_history", user_id="u_missing") is None

    def test_falls_back_to_start_time_column(self) -> None:
        engine = get_storage_engine(mode="local")
        engine.insert_activities(
            "u1",
            [
                {
                    "activity_id": "a1",
                    "activity_name": "Run 1",
                    "start_time": "2026-04-02T07:00:00",
                    "duration_seconds": 1800.0,
                    "distance_meters": 5000.0,
                },
                {
                    "activity_id": "a2",
                    "activity_name": "Run 2",
                    "start_time": "2026-04-06T08:30:00",
                    "duration_seconds": 2400.0,
                    "distance_meters": 7000.0,
                },
            ],
        )

        result = etl_job.get_last_sync_date("activities", user_id="u1")
        assert result == pd.Timestamp("2026-04-06T08:30:00")

    def test_returns_none_when_no_date_or_start_time_column(self) -> None:
        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            conn.execute("CREATE TABLE meta_table (id INTEGER, label VARCHAR);")
        finally:
            conn.close()

        assert etl_job.get_last_sync_date("meta_table") is None

    def test_returns_none_on_duckdb_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(duckdb, "connect", MagicMock(side_effect=RuntimeError("DuckDB locked")))
        assert etl_job.get_last_sync_date("daily_physiology", user_id="u1") is None


class TestUpsertToLocalStorage:
    def test_empty_dataframe_is_noop(self) -> None:
        empty_df = pd.DataFrame()
        etl_job._upsert_to_local_storage(empty_df, "custom_empty_table", user_id="u1")

        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            row = conn.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_name = ?",
                ["custom_empty_table"],
            ).fetchone()
            assert row is not None
            assert row[0] == 0
        finally:
            conn.close()

    def test_creates_new_table_and_upserts_without_duplicates(self) -> None:
        df_initial = pd.DataFrame(
            [
                {"date": "2026-04-01", "val": 10},
                {"date": "2026-04-02", "val": 20},
            ]
        )
        etl_job._upsert_to_local_storage(
            df_initial, "custom_metrics", unique_key="date", user_id="u1"
        )

        df_update = pd.DataFrame(
            [
                {"date": "2026-04-02", "val": 99},
                {"date": "2026-04-03", "val": 30},
            ]
        )
        etl_job._upsert_to_local_storage(
            df_update, "custom_metrics", unique_key="date", user_id="u1"
        )

        # Another user's row on the same date should remain untouched
        df_other_user = pd.DataFrame([{"date": "2026-04-02", "val": 50}])
        etl_job._upsert_to_local_storage(
            df_other_user, "custom_metrics", unique_key="date", user_id="u2"
        )

        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            rows_u1 = conn.execute(
                "SELECT date, val FROM custom_metrics WHERE user_id = 'u1' ORDER BY date"
            ).fetchall()
            rows_u2 = conn.execute(
                "SELECT date, val FROM custom_metrics WHERE user_id = 'u2' ORDER BY date"
            ).fetchall()
        finally:
            conn.close()

        assert rows_u1 == [("2026-04-01", 10), ("2026-04-02", 99), ("2026-04-03", 30)]
        assert rows_u2 == [("2026-04-02", 50)]

    def test_composite_unique_key_upsert(self) -> None:
        df1 = pd.DataFrame(
            [
                {"date": "2026-04-01", "metric_id": 1, "score": 70},
                {"date": "2026-04-01", "metric_id": 2, "score": 80},
            ]
        )
        etl_job._upsert_to_local_storage(
            df1, "composite_metrics", unique_key=["date", "metric_id"], user_id="u1"
        )

        df2 = pd.DataFrame([{"date": "2026-04-01", "metric_id": 2, "score": 95}])
        etl_job._upsert_to_local_storage(
            df2, "composite_metrics", unique_key=["date", "metric_id"], user_id="u1"
        )

        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            rows = conn.execute(
                "SELECT metric_id, score FROM composite_metrics ORDER BY metric_id"
            ).fetchall()
        finally:
            conn.close()

        assert rows == [(1, 70), (2, 95)]

    def test_recent_activities_syncs_canonical_activities_table(self) -> None:
        df = pd.DataFrame(
            [
                {
                    "id": "act_100",
                    "name": "Morning Threshold",
                    "type": "running",
                    "date": "2026-04-05T07:15:00",
                    "moving_duration_sec": 2700.0,
                    "distance_m": 10000.0,
                    "avg_hr": 162.0,
                    "max_hr": 178.0,
                    "aerobic_training_effect": 3.8,
                    "anaerobic_training_effect": 1.2,
                    "trimp": 88.5,
                }
            ]
        )
        etl_job._upsert_to_local_storage(df, "recent_activities", unique_key="id", user_id="u1")

        engine = get_storage_engine(mode="local")
        activities = engine.get_recent_activities("u1", limit=5)
        assert len(activities) == 1
        assert activities[0]["activity_id"] == "act_100"
        assert activities[0]["activity_name"] == "Morning Threshold"
        assert activities[0]["distance_meters"] == 10000.0
        assert activities[0]["avg_heart_rate"] == 162.0

    def test_hrv_history_syncs_canonical_daily_physiology_table(self) -> None:
        df = pd.DataFrame(
            [
                {
                    "date": "2026-04-05",
                    "avg_hrv": 64.5,
                    "resting_heart_rate": 49,
                    "sleep_score": 84,
                }
            ]
        )
        etl_job._upsert_to_local_storage(df, "hrv_history", unique_key="date", user_id="u1")

        engine = get_storage_engine(mode="local")
        conn = duckdb.connect(engine.duckdb_path)  # type: ignore[attr-defined]
        try:
            row = conn.execute(
                "SELECT hrv_rmssd, resting_heart_rate FROM daily_physiology WHERE user_id = 'u1'"
            ).fetchone()
        finally:
            conn.close()

        assert row is not None
        assert row[0] == 64.5
        assert row[1] == 49

    def test_upsert_to_bq_delegates_to_local_in_local_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_bq = MagicMock()
        monkeypatch.setattr(etl_job.bigquery, "Client", mock_bq)

        df = pd.DataFrame([{"date": "2026-04-07", "rhr": 47}])
        etl_job.upsert_to_bq(df, "custom_bq_skip", unique_key="date", user_id="u1")

        mock_bq.assert_not_called()
        assert etl_job.get_last_sync_date("custom_bq_skip", user_id="u1") == pd.Timestamp(
            "2026-04-07"
        )

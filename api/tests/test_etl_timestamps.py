"""Regression tests for pandas datetime-resolution-safe epoch conversions in etl_job."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest

from src.tools import etl_job


def _expected_epoch(iso_str: str) -> int:
    return int(datetime.fromisoformat(iso_str).astimezone(UTC).timestamp())


class TestSeriesToEpochSeconds:
    @pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
    def test_handles_all_pandas_datetime_resolutions(self, unit: str) -> None:
        raw = pd.Series(pd.to_datetime(["2026-12-22 18:30:00"]).as_unit(unit))
        result = etl_job._series_to_epoch_seconds(
            raw, col_name="date", table_name="recent_activities"
        )
        assert int(result.iloc[0]) == _expected_epoch("2026-12-22T18:30:00+00:00")
        assert str(result.dtype) == "Int64"

    def test_handles_naive_and_tz_aware_strings(self) -> None:
        naive = pd.Series(["2026-12-22 18:30:00"])
        res_naive = etl_job._series_to_epoch_seconds(
            naive, col_name="date", table_name="recent_activities"
        )
        assert int(res_naive.iloc[0]) == _expected_epoch("2026-12-22T18:30:00+00:00")

        utc_str = pd.Series(["2026-12-22T21:30:00Z"])
        res_utc = etl_job._series_to_epoch_seconds(
            utc_str, col_name="date", table_name="recent_activities"
        )
        assert int(res_utc.iloc[0]) == _expected_epoch("2026-12-22T21:30:00+00:00")

        offset_str = pd.Series(["2026-12-22T18:30:00-03:00"])
        res_offset = etl_job._series_to_epoch_seconds(
            offset_str, col_name="date", table_name="recent_activities"
        )
        assert int(res_offset.iloc[0]) == _expected_epoch("2026-12-22T21:30:00+00:00")

    def test_preserves_missing_values_as_na(self) -> None:
        raw = pd.Series(["2026-12-22 18:30:00", None])
        result = etl_job._series_to_epoch_seconds(
            raw, col_name="date", table_name="recent_activities"
        )
        assert int(result.iloc[0]) == _expected_epoch("2026-12-22T18:30:00+00:00")
        assert pd.isna(result.iloc[1])

    def test_preserves_already_epoch_numeric_seconds(self) -> None:
        expected = _expected_epoch("2026-12-22T18:30:00+00:00")
        raw = pd.Series([expected], dtype="int64")
        result = etl_job._series_to_epoch_seconds(
            raw, col_name="date", table_name="recent_activities"
        )
        assert int(result.iloc[0]) == expected

    def test_rejects_pandas3_corrupted_1970_epoch(self) -> None:
        # Exact corrupted value produced by pandas 3.1.1 (us // 10**9) for 2026-12-22
        corrupted = pd.Series([1797964], dtype="int64")
        with pytest.raises(ValueError, match="out-of-range Unix epoch seconds"):
            etl_job._series_to_epoch_seconds(
                corrupted, col_name="date", table_name="recent_activities"
            )

    def test_rejects_far_future_epoch(self) -> None:
        far_future = pd.Series(["2099-01-01 00:00:00"])
        with pytest.raises(ValueError, match="out-of-range Unix epoch seconds"):
            etl_job._series_to_epoch_seconds(
                far_future, col_name="date", table_name="recent_activities"
            )


class TestParseLastSyncValue:
    def test_parses_int_epoch_as_seconds(self) -> None:
        epoch = _expected_epoch("2026-12-22T18:30:00+00:00")
        ts = etl_job._parse_last_sync_value(epoch)
        assert ts is not None
        assert ts.year == 2026
        assert ts.month == 12
        assert ts.day == 22

    def test_parses_date_string_and_none(self) -> None:
        assert etl_job._parse_last_sync_value(None) is None
        ts = etl_job._parse_last_sync_value("2026-12-22")
        assert ts == pd.Timestamp("2026-12-22")


class TestBigQueryTimestampRegression:
    def test_get_last_sync_date_handles_bq_int64_seconds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_MODE", "gcp")
        monkeypatch.setattr(etl_job, "PROJECT_ID", "test-proj")
        monkeypatch.setattr(etl_job, "DATASET_NAME", "test_ds")

        epoch = _expected_epoch("2026-12-22T18:30:00+00:00")
        row = MagicMock(last_date=epoch)
        mock_client = MagicMock()
        mock_client.query.return_value.result.return_value = iter([row])
        monkeypatch.setattr(etl_job.bigquery, "Client", lambda project: mock_client)

        last = etl_job.get_last_sync_date("recent_activities", user_id="fsirio")
        assert last is not None
        assert last.year == 2026
        assert last.month == 12
        assert last.day == 22

    def test_upsert_to_bq_writes_2026_epoch_seconds_not_1970(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_MODE", "gcp")
        monkeypatch.setattr(etl_job, "PROJECT_ID", "test-proj")
        monkeypatch.setattr(etl_job, "DATASET_NAME", "test_ds")

        id_field = MagicMock(field_type="STRING")
        id_field.name = "id"
        date_field = MagicMock(field_type="INT64")
        date_field.name = "date"
        user_field = MagicMock(field_type="STRING")
        user_field.name = "user_id"

        mock_table = MagicMock()
        mock_table.schema = [id_field, date_field, user_field]

        captured_dfs: list[pd.DataFrame] = []

        def fake_load(df: pd.DataFrame, table_id: str, job_config: object) -> MagicMock:
            captured_dfs.append(df.copy())
            return MagicMock()

        mock_client = MagicMock()
        mock_client.get_table.return_value = mock_table
        mock_client.load_table_from_dataframe.side_effect = fake_load
        monkeypatch.setattr(etl_job.bigquery, "Client", lambda project: mock_client)

        df = pd.DataFrame([{"id": "25478731745", "date": "2026-12-22 18:30:00"}])
        etl_job.upsert_to_bq(df, "recent_activities", unique_key="id", user_id="fsirio")

        assert len(captured_dfs) == 1
        written_epoch = int(captured_dfs[0]["date"].iloc[0])
        assert written_epoch == _expected_epoch("2026-12-22T18:30:00+00:00")
        assert written_epoch > 946_684_800

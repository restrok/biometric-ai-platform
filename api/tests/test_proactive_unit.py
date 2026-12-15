"""Unit tests for proactive analysis helpers in src.agent.proactive."""

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.agent import proactive


class TestSafeLocaltime:
    def test_seconds_timestamp(self) -> None:
        ts = 1_700_000_000
        assert proactive._safe_localtime(ts) == time.localtime(ts)

    def test_milliseconds_timestamp(self) -> None:
        ts_sec = 1_700_000_000
        assert proactive._safe_localtime(ts_sec * 1_000) == time.localtime(ts_sec)

    def test_microseconds_timestamp(self) -> None:
        ts_sec = 1_700_000_000
        assert proactive._safe_localtime(ts_sec * 1_000_000) == time.localtime(ts_sec)

    def test_nanoseconds_timestamp(self) -> None:
        ts_sec = 1_700_000_000
        assert proactive._safe_localtime(ts_sec * 1_000_000_000) == time.localtime(ts_sec)

    @pytest.mark.parametrize("bad_ts", [None, "2026-01-01", [], {}])
    def test_non_numeric_falls_back_to_current_time(self, bad_ts: object) -> None:
        result = proactive._safe_localtime(bad_ts)
        assert isinstance(result, time.struct_time)

    def test_overflow_falls_back_to_current_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fallback = time.struct_time((2026, 1, 1, 8, 0, 0, 3, 1, 0))
        calls = 0
        real_localtime = time.localtime

        def fake_localtime(secs: float | None = None) -> time.struct_time:
            nonlocal calls
            calls += 1
            if secs is not None and calls == 1:
                raise OverflowError("timestamp out of range")
            return fallback if secs is None else real_localtime(secs)

        monkeypatch.setattr(proactive.time, "localtime", fake_localtime)
        assert proactive._safe_localtime(1_700_000_000) == fallback


class TestAnalyzeMetabolicCost:
    def test_alerts_and_logs_when_hr_per_step_exceeds_threshold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"hr_per_step": 1.12}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)

        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._analyze_metabolic_cost("u1", "act_1", "Tempo Run", 1_700_000_000)

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert "Tempo Run" in sent_msg
        assert "1.12 HR/Step" in sent_msg
        mock_log.assert_called_once_with("u1", "act_1", "metabolic", sent_msg)

    def test_does_not_log_if_notification_send_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"hr_per_step": 1.05}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        monkeypatch.setattr(proactive, "send_proactive_notification", MagicMock(return_value=False))
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._analyze_metabolic_cost("u1", "act_1", "Tempo Run", 1_700_000_000)
        mock_log.assert_not_called()

    def test_no_alert_when_hr_per_step_within_threshold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"hr_per_step": 0.95}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_metabolic_cost("u1", "act_1", "Easy Run", 1_700_000_000)
        mock_send.assert_not_called()


class TestAnalyzeHydration:
    def test_alerts_with_computed_liters_when_drift_above_five_pct(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"aerobic_decoupling_pct": "8.0%"}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)

        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._analyze_hydration("u1", "act_2", "Long Run", 1_700_000_000)

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert "0.8L of electrolytes" in sent_msg
        assert "8.0%" in sent_msg
        mock_log.assert_called_once_with("u1", "act_2", "hydration", sent_msg)

    def test_caps_rehydration_at_1_5_liters(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"aerobic_decoupling_pct": "25.0%"}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)

        mock_send = MagicMock(return_value=True)
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", MagicMock())

        proactive._analyze_hydration("u1", "act_3", "Hot Marathon", 1_700_000_000)
        assert "1.5L of electrolytes" in mock_send.call_args[0][1]

    def test_no_alert_when_drift_at_or_below_five_pct(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"aerobic_decoupling_pct": "5.0%"}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_hydration("u1", "act_4", "Recovery Jog", 1_700_000_000)
        mock_send.assert_not_called()

    def test_invalid_decoupling_string_is_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"aerobic_decoupling_pct": "N/A"}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_hydration("u1", "act_5", "Track", 1_700_000_000)
        mock_send.assert_not_called()


class TestAnalyzeHrvStatus:
    @pytest.mark.parametrize("status", ["UNBALANCED", "LOW"])
    def test_unbalanced_or_low_hrv_sends_and_logs_if_not_notified(
        self, monkeypatch: pytest.MonkeyPatch, status: str
    ) -> None:
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {
            "hrv": [
                {
                    "status": status,
                    "date": "2026-04-01",
                    "avg_hrv": 42,
                    "baseline_low": 55,
                    "baseline_high": 75,
                }
            ]
        }
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        monkeypatch.setattr(
            proactive,
            "get_config",
            lambda: {"project_id": "proj", "dataset_id": "ds"},
        )
        monkeypatch.setattr(proactive.bigquery, "Client", MagicMock())
        monkeypatch.setattr(proactive, "_has_been_notified", MagicMock(return_value=False))
        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._analyze_hrv_status("u1")

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert status in sent_msg
        assert "42ms" in sent_msg
        assert "55-75ms" in sent_msg
        mock_log.assert_called_once_with("u1", "2026-04-01", "hrv_stress", sent_msg)

    def test_skips_when_already_notified(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {"hrv": [{"status": "LOW", "date": "2026-04-01"}]}
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        monkeypatch.setattr(
            proactive,
            "get_config",
            lambda: {"project_id": "proj", "dataset_id": "ds"},
        )
        monkeypatch.setattr(proactive.bigquery, "Client", MagicMock())
        monkeypatch.setattr(proactive, "_has_been_notified", MagicMock(return_value=True))
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_hrv_status("u1")
        mock_send.assert_not_called()

    def test_balanced_or_empty_hrv_does_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {"hrv": [{"status": "BALANCED", "date": "2026-04-01"}]}
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        mock_bq = MagicMock()
        monkeypatch.setattr(proactive.bigquery, "Client", mock_bq)

        proactive._analyze_hrv_status("u1")
        mock_bq.assert_not_called()

        mock_ret.invoke.return_value = {"hrv": []}
        proactive._analyze_hrv_status("u1")
        mock_bq.assert_not_called()


class TestAnalyzeNeuromuscularFatigue:
    def test_alerts_when_gct_drift_exceeds_four_percent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"gct_first_half": 250.0, "gct_second_half": 265.0}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)

        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._analyze_neuromuscular_fatigue("u1", "act_10", "Intervals", 1_700_000_000)

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert "6.0%" in sent_msg
        assert "Intervals" in sent_msg
        mock_log.assert_called_once_with("u1", "act_10", "neuromuscular", sent_msg)

    def test_no_alert_when_gct_drift_within_threshold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"gct_first_half": 250.0, "gct_second_half": 258.0}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_neuromuscular_fatigue("u1", "act_11", "Easy", 1_700_000_000)
        mock_send.assert_not_called()

    def test_zero_gct_first_half_is_safe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_eff = MagicMock()
        mock_eff.invoke.return_value = {"gct_first_half": 0, "gct_second_half": 250}
        monkeypatch.setattr(proactive, "analyze_activity_efficiency", mock_eff)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._analyze_neuromuscular_fatigue("u1", "act_12", "Walk", 1_700_000_000)
        mock_send.assert_not_called()


class TestCheckHealthPreSymptoms:
    def test_critical_deviation_triggers_immune_radar(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Baseline HRV: [70, 72, 68, 71, 69, 70] -> mean ~70, std ~1.41; today=40 -> Z << -1.5
        # Baseline RHR: [48, 49, 47, 48, 49, 48] -> mean ~48.17, std ~0.75; today=60 -> Z >> 1.5
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {
            "hrv": [
                {"date": "2026-04-02", "avg_hrv": 40},
                {"date": "2026-04-01", "avg_hrv": 70},
                {"date": "2026-03-31", "avg_hrv": 72},
                {"date": "2026-03-30", "avg_hrv": 68},
                {"date": "2026-03-29", "avg_hrv": 71},
                {"date": "2026-03-28", "avg_hrv": 69},
                {"date": "2026-03-27", "avg_hrv": 70},
            ],
            "daily_physiology_7d": [
                {"resting_heart_rate": 60},
                {"resting_heart_rate": 48},
                {"resting_heart_rate": 49},
                {"resting_heart_rate": 47},
                {"resting_heart_rate": 48},
                {"resting_heart_rate": 49},
                {"resting_heart_rate": 48},
            ],
        }
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._check_health_pre_symptoms("u1")

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert "Immune Radar Alert" in sent_msg
        mock_log.assert_called_once_with("u1", "health", "immune_radar", sent_msg)

    def test_mild_hrv_drop_triggers_hrv_warning(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {
            "hrv": [
                {"date": "2026-04-02", "avg_hrv": 55},
                {"date": "2026-04-01", "avg_hrv": 70},
                {"date": "2026-03-31", "avg_hrv": 72},
                {"date": "2026-03-30", "avg_hrv": 68},
                {"date": "2026-03-29", "avg_hrv": 71},
                {"date": "2026-03-28", "avg_hrv": 69},
                {"date": "2026-03-27", "avg_hrv": 70},
            ],
            "daily_physiology_7d": [
                {"resting_heart_rate": 48},
                {"resting_heart_rate": 48},
                {"resting_heart_rate": 49},
                {"resting_heart_rate": 47},
                {"resting_heart_rate": 48},
                {"resting_heart_rate": 49},
                {"resting_heart_rate": 48},
            ],
        }
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        monkeypatch.setattr(
            proactive, "get_config", lambda: {"project_id": "proj", "dataset_id": "ds"}
        )
        monkeypatch.setattr(proactive.bigquery, "Client", MagicMock())
        monkeypatch.setattr(proactive, "_has_been_notified", MagicMock(return_value=False))
        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._check_health_pre_symptoms("u1")

        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][1]
        assert "Health Warning: Low Readiness" in sent_msg
        mock_log.assert_called_once_with("u1", "2026-04-02", "hrv_warning", sent_msg)

    def test_insufficient_history_skips_analysis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_ret = MagicMock()
        mock_ret.invoke.return_value = {"hrv": [{"avg_hrv": 50}] * 4}
        monkeypatch.setattr(proactive, "retrieve_biometric_data", mock_ret)
        mock_send = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)

        proactive._check_health_pre_symptoms("u1")
        mock_send.assert_not_called()


class TestNotificationLogHelpers:
    def test_ensure_log_table_exists_creates_when_missing(self) -> None:
        client = MagicMock()
        client.get_table.side_effect = RuntimeError("Not found")

        proactive._ensure_log_table_exists(client, "proj.ds.proactive_notifications_log")
        client.create_table.assert_called_once()

    def test_ensure_log_table_exists_skips_create_when_present(self) -> None:
        client = MagicMock()
        proactive._ensure_log_table_exists(client, "proj.ds.proactive_notifications_log")
        client.create_table.assert_not_called()

    @pytest.mark.parametrize(("count_val", "expected"), [(0, False), (2, True)])
    def test_has_been_notified(
        self, monkeypatch: pytest.MonkeyPatch, count_val: int, expected: bool
    ) -> None:
        monkeypatch.setattr(proactive, "_ensure_log_table_exists", MagicMock())
        client = MagicMock()
        client.project = "proj"
        client.query.return_value.result.return_value = [SimpleNamespace(count=count_val)]

        assert proactive._has_been_notified(client, "ds", "u1", "ent_1", "hydration") is expected

    def test_log_notification_inserts_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            proactive, "get_config", lambda: {"project_id": "proj", "dataset_id": "ds"}
        )
        client = MagicMock()
        monkeypatch.setattr(proactive.bigquery, "Client", MagicMock(return_value=client))

        proactive._log_notification("u1", "act_9", "metabolic", "msg body")
        client.insert_rows_json.assert_called_once()
        table_id, rows = client.insert_rows_json.call_args[0]
        assert table_id == "proj.ds.proactive_notifications_log"
        assert rows[0]["user_id"] == "u1"
        assert rows[0]["entity_id"] == "act_9"
        assert rows[0]["type"] == "metabolic"
        assert rows[0]["message"] == "msg body"

    def test_request_rpe_sends_and_logs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_send = MagicMock(return_value=True)
        mock_log = MagicMock()
        monkeypatch.setattr(proactive, "send_proactive_notification", mock_send)
        monkeypatch.setattr(proactive, "_log_notification", mock_log)

        proactive._request_rpe("u1", "act_55", "Morning 10K")
        mock_send.assert_called_once()
        assert "Morning 10K" in mock_send.call_args[0][1]
        mock_log.assert_called_once_with("u1", "act_55", "rpe_request", mock_send.call_args[0][1])

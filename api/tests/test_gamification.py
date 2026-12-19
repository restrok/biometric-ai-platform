"""Tests for Loop #4 biometric gamification engine and REST endpoints."""

import os
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from src.gamification.engine import (
    compute_gamification_summary,
    level_from_xp,
    rank_for_level,
    xp_threshold_for_level,
)
from src.storage.factory import get_storage_engine, reset_storage_engine


def test_xp_level_curve_and_ranks() -> None:
    assert xp_threshold_for_level(1) == 0
    assert xp_threshold_for_level(2) == 500
    assert xp_threshold_for_level(3) == 1500

    lvl, into, needed, prog = level_from_xp(750)
    assert lvl == 2
    assert into == 250
    assert needed == 1000
    assert prog == 0.25

    assert rank_for_level(1) == "Trail Initiate"
    assert rank_for_level(3) == "Aerobic Scout"
    assert rank_for_level(5) == "Tempo Ranger"
    assert rank_for_level(8) == "Threshold Vanguard"
    assert rank_for_level(12) == "VO2 Tactician"
    assert rank_for_level(16) == "Apex Physiologist"


def test_compute_gamification_streaks_freeze_badges_and_quests() -> None:
    today = date(2026, 12, 19)
    # 3 runs this week (Z2 aerobic bonus), 4 nights sleep >= 80, rest day protected by shield
    activities = [
        {
            "activity_id": "a1",
            "activity_name": "Easy Z2",
            "start_time": today.isoformat() + "T07:00:00Z",
            "distance_meters": 10000.0,
            "avg_heart_rate": 145,
        },
        {
            "activity_id": "a2",
            "activity_name": "Aerobic Run",
            "start_time": (today - timedelta(days=2)).isoformat() + "T07:00:00Z",
            "distance_meters": 10000.0,
            "avg_heart_rate": 148,
        },
        {
            "activity_id": "a3",
            "activity_name": "Long Z2",
            "start_time": (today - timedelta(days=3)).isoformat() + "T07:00:00Z",
            "distance_meters": 12000.0,
            "avg_heart_rate": 150,
        },
    ]
    physio = [
        {"date": (today - timedelta(days=i)).isoformat(), "sleep_score": 88, "hrv_rmssd": 65.0}
        for i in range(5)
    ]
    summary, state = compute_gamification_summary(
        user_id="rpg_athlete",
        activities=activities,
        daily_physiology=physio,
        profile={"custom_z2_max": 156, "weekly_km_target": 25.0},
        health_status={"date": today.isoformat(), "feeling": "Strong"},
        today=today,
    )
    assert summary.total_xp > 500
    assert summary.level >= 2
    assert summary.streak.current_streak == 5
    assert summary.streak.freeze_shields >= 1
    assert summary.weekly_km == 32.0
    assert all(q.completed for q in summary.quests)

    unlocked = {b.id for b in summary.badges if b.unlocked}
    for expected in (
        "first_stride",
        "consistency_3d",
        "sleep_monk",
        "aerobic_architect",
        "distance_25k",
        "hrv_resilient",
        "mindful_athlete",
    ):
        assert expected in unlocked
    assert state["best_streak"] == 5

    # Second computation preserves unlock timestamps (no duplicate newly_unlocked)
    summary2, _ = compute_gamification_summary(
        user_id="rpg_athlete",
        activities=activities,
        daily_physiology=physio,
        profile={"custom_z2_max": 156, "weekly_km_target": 25.0},
        health_status={"date": today.isoformat(), "feeling": "Strong"},
        persisted_state=state,
        today=today,
    )
    assert summary2.newly_unlocked_badges == []


def test_gamification_rest_endpoints_and_sqlite_persistence(tmp_path: Path) -> None:
    with patch.dict(
        os.environ,
        {
            "STORAGE_MODE": "local",
            "BIOMETRIC_DATA_DIR": str(tmp_path),
            "ATHLETE_ID": "gamify_user",
        },
        clear=False,
    ):
        reset_storage_engine()
        eng = get_storage_engine(mode="local")
        eng.insert_activities(
            "gamify_user",
            [
                {
                    "activity_id": "g1",
                    "activity_name": "Morning Base",
                    "start_time": date.today().isoformat() + "T07:30:00Z",
                    "distance_meters": 6000.0,
                    "avg_heart_rate": 140,
                }
            ],
        )

        with TestClient(app) as tc:
            s_resp = tc.get("/api/v1/gamification/summary")
            assert s_resp.status_code == 200
            s_data = s_resp.json()
            assert s_data["user_id"] == "gamify_user"
            assert s_data["total_xp"] > 0
            assert s_data["badges_total"] == 11

            b_resp = tc.get("/api/v1/gamification/badges")
            assert b_resp.status_code == 200
            assert len(b_resp.json()["badges"]) == 11

            q_resp = tc.get("/api/v1/gamification/quests")
            assert q_resp.status_code == 200
            assert len(q_resp.json()["quests"]) == 3

            c_resp = tc.post(
                "/api/v1/gamification/checkin",
                json={"feeling": "Energized", "fatigue_level": 2, "notes": "Great legs"},
            )
            assert c_resp.status_code == 200
            c_data = c_resp.json()
            assert c_data["status"] == "success"
            assert c_data["gamification"]["total_xp"] > s_data["total_xp"]

            # Persisted in SQLite
            persisted = eng.get_gamification_state("gamify_user")
            assert persisted["total_xp"] == c_data["gamification"]["total_xp"]

            # Validation bounds
            bad = tc.post("/api/v1/gamification/checkin", json={"feeling": "", "fatigue_level": 20})
            assert bad.status_code == 422
        reset_storage_engine()

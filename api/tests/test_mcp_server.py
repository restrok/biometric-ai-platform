"""Tests for Loop #5 hardened MCP server tools and pure-ASGI MCPAuthMiddleware."""

import json
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.mcp_server import (
    mcp_claim_daily_mission,
    mcp_daily_checkin,
    mcp_get_athlete_profile,
    mcp_get_gamification_status,
    mcp_get_readiness_brief,
    mcp_get_weekly_quests,
    mcp_query_macro_load_history,
    mcp_retrieve_biometric_data,
    mcp_sync_biometric_data,
    mcp_update_user_zones,
)
from src.security.middleware import MCPAuthMiddleware
from src.storage.factory import get_storage_engine, reset_storage_engine


def test_mcp_gamification_checkin_and_profile_tools(tmp_path: Path) -> None:
    with patch.dict(
        os.environ,
        {
            "STORAGE_MODE": "local",
            "BIOMETRIC_DATA_DIR": str(tmp_path),
            "ATHLETE_ID": "mcp_runner",
            "ATHLETE_CONFIG_PATH": str(tmp_path / "athlete.json"),
        },
        clear=False,
    ):
        reset_storage_engine()
        eng = get_storage_engine(mode="local")
        eng.insert_activities(
            "mcp_runner",
            [
                {
                    "activity_id": "m1",
                    "activity_name": "Tempo Check",
                    "start_time": date.today().isoformat() + "T07:00:00Z",
                    "distance_meters": 8000.0,
                    "avg_heart_rate": 150,
                }
            ],
        )

        # Default single-athlete resolution (user_id omitted)
        status_data = json.loads(mcp_get_gamification_status())
        assert status_data["user_id"] == "mcp_runner"
        assert status_data["total_xp"] > 0

        quests_data = json.loads(mcp_get_weekly_quests())
        assert quests_data["user_id"] == "mcp_runner"
        assert len(quests_data["quests"]) == 3

        checkin_data = json.loads(mcp_daily_checkin(feeling="Ready", fatigue_level=2))
        assert checkin_data["status"] == "success"
        assert checkin_data["total_xp"] > status_data["total_xp"]

        prof_data = json.loads(mcp_get_athlete_profile())
        assert prof_data["athlete_id"] == "mcp_runner"
        assert "config" in prof_data

        brief = json.loads(mcp_get_readiness_brief())
        assert brief["user_id"] == "mcp_runner"
        assert 0 <= brief["readiness"]["score"] <= 100
        assert "aerobic" in brief["attributes"]

        claimed = json.loads(mcp_claim_daily_mission("daily_mobility"))
        assert claimed["status"] == "success"
        assert claimed["xp_awarded"] == 20
        reset_storage_engine()


def test_mcp_strict_input_validation_returns_json_errors() -> None:
    for raw in (
        mcp_retrieve_biometric_data(user_id="../evil"),
        mcp_retrieve_biometric_data(limit=500),
        mcp_query_macro_load_history(group_by="yearly"),
        mcp_update_user_zones(z1_max=160, z2_max=150, z3_max=170, z4_max=180),
        mcp_sync_biometric_data(days_back=999),
        mcp_daily_checkin(feeling="", fatigue_level=3),
        mcp_daily_checkin(feeling="Good", fatigue_level=99),
    ):
        parsed = json.loads(raw)
        assert parsed["error"] == "validation_error"
        assert parsed["detail"]


def test_mcp_auth_middleware_enforces_api_key(tmp_path: Path) -> None:
    mini = FastAPI()

    @mini.get("/sse")
    def _sse() -> dict[str, str]:
        return {"status": "connected"}

    wrapped = FastAPI()
    wrapped.mount("/mcp", MCPAuthMiddleware(mini))

    with patch.dict(
        os.environ,
        {
            "STORAGE_MODE": "local",
            "BIOMETRIC_DATA_DIR": str(tmp_path),
            "AUTH_DISABLED": "false",
            "BIOMETRIC_API_KEY": "mcp-master-secret",
        },
        clear=False,
    ):
        reset_storage_engine()
        with TestClient(wrapped) as tc:
            assert tc.get("/mcp/sse").status_code == 401
            assert tc.get("/mcp/sse", headers={"X-API-Key": "wrong"}).status_code == 403
            ok = tc.get("/mcp/sse", headers={"X-API-Key": "mcp-master-secret"})
            assert ok.status_code == 200
            assert ok.json() == {"status": "connected"}
        reset_storage_engine()

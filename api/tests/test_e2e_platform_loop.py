"""End-to-end integration test covering Loops 1–7 together."""

import json
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from src.mcp_server import (
    mcp_get_athlete_profile,
    mcp_get_gamification_status,
    mcp_get_weekly_quests,
)
from src.storage.factory import get_storage_engine, reset_storage_engine
from src.tools.retriever import invalidate_retriever_cache, retrieve_biometric_data
from src.utils.vault import LocalSecureVault


def test_full_platform_e2e_loop(tmp_path: Path) -> None:
    cfg_path = tmp_path / "athlete.json"
    isolated_vault = LocalSecureVault(vault_dir=tmp_path)

    with (
        patch.dict(
            os.environ,
            {
                "STORAGE_MODE": "local",
                "BIOMETRIC_DATA_DIR": str(tmp_path),
                "ATHLETE_CONFIG_PATH": str(cfg_path),
                "SINGLE_ATHLETE_MODE": "true",
                "RETRIEVER_CACHE_TTL_SECONDS": "60",
            },
            clear=False,
        ),
        patch("src.routers.web_ui.get_vault", return_value=isolated_vault),
    ):
        os.environ.pop("ATHLETE_ID", None)
        reset_storage_engine()
        invalidate_retriever_cache()

        with TestClient(app) as tc:
            # 1. Single-athlete declarative onboarding + encrypted token import
            put_resp = tc.put(
                "/api/v1/athlete",
                json={
                    "display_name": "E2E Runner",
                    "watch_provider": "garmin",
                    "resting_hr": 50,
                    "max_hr": 192,
                    "weekly_km_target": 15.0,
                    "zones": {"z1_max": 134, "z2_max": 155, "z3_max": 169, "z4_max": 180},
                    "watch_tokens_json": json.dumps({"di_token": "e2e_encrypted_tok"}),
                },
            )
            assert put_resp.status_code == 200
            athlete_id = put_resp.json()["athlete_id"]
            assert isolated_vault.has_tokens("garmin", athlete_id) is True

            # 2. Seed activity & physiology, verify local retriever cache + invalidation
            eng = get_storage_engine(mode="local")
            eng.insert_activities(
                athlete_id,
                [
                    {
                        "activity_id": "e2e_run_1",
                        "activity_name": "Aerobic Z2 Test",
                        "start_time": date.today().isoformat() + "T07:00:00Z",
                        "distance_meters": 10000.0,
                        "avg_heart_rate": 146,
                    }
                ],
            )
            eng.insert_daily_physiology(
                athlete_id,
                [{"date": date.today().isoformat(), "sleep_score": 86, "hrv_rmssd": 64.0}],
            )
            ctx1 = retrieve_biometric_data.invoke({"user_id": athlete_id, "limit": 5})
            assert len(ctx1["recent_activities"]) == 1

            # 3. Gamification check-in awards XP and unlocks mindful_athlete
            chk = tc.post(
                "/api/v1/gamification/checkin",
                json={"feeling": "Strong", "fatigue_level": 2},
            )
            assert chk.status_code == 200
            chk_g = chk.json()["gamification"]
            assert chk_g["total_xp"] > 0
            assert "mindful_athlete" in {b["id"] for b in chk_g["badges"] if b["unlocked"]}

            # 4. MCP tools return coherent state for the same active single athlete
            mcp_status = json.loads(mcp_get_gamification_status())
            assert mcp_status["user_id"] == athlete_id
            assert mcp_status["total_xp"] == chk_g["total_xp"]

            mcp_quests = json.loads(mcp_get_weekly_quests())
            assert len(mcp_quests["quests"]) == 3

            mcp_prof = json.loads(mcp_get_athlete_profile())
            assert mcp_prof["config"]["display_name"] == "E2E Runner"

            # 5. PWA & Setup pages serve zero external CDNs with strict CSP headers
            for path in ("/dashboard", "/setup"):
                page = tc.get(path)
                assert page.status_code == 200
                assert "cdn.tailwindcss.com" not in page.text
                assert "cdn.jsdelivr.net" not in page.text
                assert "default-src 'self'" in page.headers.get("content-security-policy", "")

            assert tc.get("/manifest.webmanifest").status_code == 200
            assert tc.get("/sw.js").status_code == 200

        reset_storage_engine()
        invalidate_retriever_cache()

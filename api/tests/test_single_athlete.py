"""Tests for declarative single-athlete mode (Loop #2 / ADR-0002)."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from main import app
from src.storage.factory import reset_storage_engine
from src.utils.athlete import (
    AthleteConfig,
    AthleteZones,
    get_active_athlete_id,
    is_single_athlete_mode,
    load_athlete_config,
    save_athlete_config,
    sync_athlete_config_to_storage,
)
from src.utils.vault import LocalSecureVault


def test_athlete_zones_requires_monotonic_bounds() -> None:
    zones = AthleteZones(z1_max=135, z2_max=156, z3_max=170, z4_max=182)
    assert zones.z2_max == 156

    with pytest.raises(ValidationError, match="z1_max < z2_max < z3_max < z4_max"):
        AthleteZones(z1_max=150, z2_max=145, z3_max=170, z4_max=182)


def test_load_save_and_env_overrides(tmp_path: Path) -> None:
    cfg_path = tmp_path / "athlete.json"
    with patch.dict(
        os.environ,
        {
            "ATHLETE_CONFIG_PATH": str(cfg_path),
            "ATHLETE_ID": "",
            "ATHLETE_NAME": "",
            "WATCH_PROVIDER": "",
            "SINGLE_ATHLETE_MODE": "true",
        },
        clear=False,
    ):
        os.environ.pop("ATHLETE_ID", None)
        os.environ.pop("ATHLETE_NAME", None)
        os.environ.pop("WATCH_PROVIDER", None)

        assert is_single_athlete_mode() is True
        cfg = AthleteConfig(
            athlete_id="solo_runner",
            display_name="Alex",
            watch_provider="garmin",
            resting_hr=49,
            max_hr=195,
            weekly_km_target=40.0,
            zones=AthleteZones(z1_max=132, z2_max=155, z3_max=170, z4_max=183),
        )
        saved_path = save_athlete_config(cfg)
        assert saved_path == cfg_path
        assert cfg_path.exists()

        loaded = load_athlete_config()
        assert loaded.athlete_id == "solo_runner"
        assert loaded.display_name == "Alex"
        assert get_active_athlete_id() == "solo_runner"

        with patch.dict(
            os.environ,
            {"ATHLETE_ID": "env_override", "ATHLETE_NAME": "Sam", "WATCH_PROVIDER": "fitbit"},
            clear=False,
        ):
            overridden = load_athlete_config()
            assert overridden.athlete_id == "env_override"
            assert overridden.display_name == "Sam"
            assert overridden.watch_provider == "fitbit"
            assert get_active_athlete_id() == "env_override"


def test_sync_athlete_config_to_storage(tmp_path: Path) -> None:
    cfg_path = tmp_path / "athlete.json"
    with patch.dict(
        os.environ,
        {
            "STORAGE_MODE": "local",
            "BIOMETRIC_DATA_DIR": str(tmp_path),
            "ATHLETE_CONFIG_PATH": str(cfg_path),
        },
        clear=False,
    ):
        os.environ.pop("ATHLETE_ID", None)
        reset_storage_engine()
        save_athlete_config(
            AthleteConfig(
                athlete_id="sync_runner",
                display_name="Jordan",
                resting_hr=50,
                max_hr=192,
                weekly_km_target=35.0,
            )
        )
        synced = sync_athlete_config_to_storage()
        assert synced.athlete_id == "sync_runner"
        from src.storage.factory import get_storage_engine

        profile = get_storage_engine().get_user_profile("sync_runner")
        assert profile["display_name"] == "Jordan"
        assert profile["resting_hr"] == 50
        assert profile["weekly_km_target"] == 35.0
        reset_storage_engine()


def test_athlete_rest_endpoints_get_and_put(tmp_path: Path) -> None:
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
            },
            clear=False,
        ),
        patch("src.routers.web_ui.get_vault", return_value=isolated_vault),
    ):
        os.environ.pop("ATHLETE_ID", None)
        reset_storage_engine()
        with TestClient(app) as tc:
            put_resp = tc.put(
                "/api/v1/athlete",
                json={
                    "display_name": "Federico",
                    "watch_provider": "garmin",
                    "resting_hr": 48,
                    "max_hr": 196,
                    "weekly_km_target": 42.0,
                    "zones": {"z1_max": 135, "z2_max": 156, "z3_max": 170, "z4_max": 182},
                    "watch_tokens_json": json.dumps({"di_token": "tok_abc"}),
                },
            )
            assert put_resp.status_code == 200
            put_data = put_resp.json()
            assert put_data["status"] == "success"
            assert put_data["tokens_saved"] is True
            assert put_data["config"]["display_name"] == "Federico"

            get_resp = tc.get("/api/v1/athlete")
            assert get_resp.status_code == 200
            data = get_resp.json()
            assert data["single_athlete_mode"] is True
            assert data["config"]["display_name"] == "Federico"
            assert data["connected_providers"]["garmin"] is True
            assert isolated_vault.retrieve_tokens("garmin", data["athlete_id"]) == {
                "di_token": "tok_abc"
            }

            bad_json = tc.put("/api/v1/athlete", json={"watch_tokens_json": "{not-json"})
            assert bad_json.status_code == 400
        reset_storage_engine()

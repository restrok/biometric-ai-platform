"""Declarative single-athlete configuration and resolution helpers."""

import contextlib
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, model_validator

if TYPE_CHECKING:
    from src.storage.base import StorageEngine

log = logging.getLogger(__name__)

WatchProvider = Literal["garmin", "fitbit", "google_health"]
_VALID_PROVIDERS: tuple[str, ...] = ("garmin", "fitbit", "google_health")


class AthleteZones(BaseModel):
    """Monotonic heart rate training zone upper bounds (bpm)."""

    z1_max: int = Field(..., gt=0, le=230)
    z2_max: int = Field(..., gt=0, le=230)
    z3_max: int = Field(..., gt=0, le=230)
    z4_max: int = Field(..., gt=0, le=230)

    @model_validator(mode="after")
    def _validate_monotonic(self) -> "AthleteZones":
        if not (self.z1_max < self.z2_max < self.z3_max < self.z4_max):
            raise ValueError("Heart rate zones must satisfy z1_max < z2_max < z3_max < z4_max.")
        return self


class AthleteConfig(BaseModel):
    """Declarative single-athlete profile and training preferences."""

    athlete_id: str = Field(default="athlete_1", min_length=1, max_length=128)
    display_name: str = Field(default="Athlete", min_length=1, max_length=128)
    watch_provider: WatchProvider = "garmin"
    resting_hr: int | None = Field(default=None, ge=30, le=120)
    max_hr: int | None = Field(default=None, ge=120, le=230)
    weekly_km_target: float = Field(default=25.0, ge=0.0, le=300.0)
    zones: AthleteZones | None = None
    clothing_preference: str = Field(default="shorts_in_cold", max_length=64)
    goals: list[dict[str, Any]] = Field(default_factory=list)


def is_single_athlete_mode() -> bool:
    """Returns True when the platform operates in streamlined single-athlete mode."""
    return os.getenv("SINGLE_ATHLETE_MODE", "true").lower() in ("true", "1", "yes")


def get_athlete_config_path() -> Path:
    """Resolves the declarative athlete.json path."""
    explicit = os.getenv("ATHLETE_CONFIG_PATH", "").strip()
    if explicit:
        return Path(explicit)
    data_dir = (
        os.getenv("BIOMETRIC_DATA_DIR")
        or os.getenv("LOCAL_STORAGE_DIR")
        or str(Path(__file__).resolve().parents[2] / "data")
    )
    return Path(data_dir) / "athlete.json"


def load_athlete_config() -> AthleteConfig:
    """Loads athlete config from athlete.json (if present) with env var overrides."""
    raw: dict[str, Any] = {}
    cfg_path = get_athlete_config_path()
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception as e:
            log.warning(f"Failed to parse athlete config at {cfg_path}: {e}")

    env_id = (os.getenv("ATHLETE_ID") or "").strip()
    default_env_id = (os.getenv("DEFAULT_USER_ID") or "").strip()
    if env_id:
        raw["athlete_id"] = env_id
    elif "athlete_id" not in raw and default_env_id:
        raw["athlete_id"] = default_env_id

    if env_name := (os.getenv("ATHLETE_NAME") or "").strip():
        raw["display_name"] = env_name

    if env_provider := (os.getenv("WATCH_PROVIDER") or "").strip().lower():
        if env_provider in _VALID_PROVIDERS:
            raw["watch_provider"] = env_provider

    return AthleteConfig.model_validate(raw)


def save_athlete_config(cfg: AthleteConfig) -> Path:
    """Atomically persists declarative athlete configuration with 0o600 permissions."""
    cfg_path = get_athlete_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = cfg.model_dump_json(indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=".athlete_", suffix=".tmp", dir=str(cfg_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            tmp_file.write(payload + "\n")
        with contextlib.suppress(OSError):
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, cfg_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return cfg_path


def get_active_athlete_id() -> str:
    """Resolves the active athlete identifier without multi-tenant ceremony."""
    if env_id := (os.getenv("ATHLETE_ID") or "").strip():
        return env_id
    cfg_path = get_athlete_config_path()
    if cfg_path.exists():
        return load_athlete_config().athlete_id
    return (os.getenv("DEFAULT_USER_ID") or "athlete_1").strip() or "athlete_1"


def sync_athlete_config_to_storage(engine: "StorageEngine | None" = None) -> AthleteConfig:
    """Merges declarative athlete config into the configured StorageEngine profile."""
    from src.storage.factory import get_storage_engine

    cfg = load_athlete_config()
    store = engine or get_storage_engine()
    existing = store.get_user_profile(cfg.athlete_id) or {}
    updates: dict[str, Any] = {
        "user_id": cfg.athlete_id,
        "display_name": cfg.display_name,
        "watch_provider": cfg.watch_provider,
        "weekly_km_target": cfg.weekly_km_target,
        "clothing_preference": cfg.clothing_preference,
    }
    if cfg.resting_hr is not None:
        updates["resting_hr"] = cfg.resting_hr
    if cfg.max_hr is not None:
        updates["max_hr"] = cfg.max_hr
    if cfg.zones is not None:
        updates["custom_zones"] = cfg.zones.model_dump()
        updates["custom_z1_max"] = cfg.zones.z1_max
        updates["custom_z2_max"] = cfg.zones.z2_max
        updates["custom_z3_max"] = cfg.zones.z3_max
        updates["custom_z4_max"] = cfg.zones.z4_max
    if cfg.goals:
        updates["active_goals"] = cfg.goals

    merged = {**existing, **updates}
    store.update_user_profile(cfg.athlete_id, merged)
    return cfg

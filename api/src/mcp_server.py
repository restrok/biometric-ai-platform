"""Model Context Protocol (MCP) Server for Biometric AI Platform.

Exposes coaching, analytics, gamification, and athlete tools via hardened SSE endpoint.
"""

import json
import logging
import re
from typing import Any

from mcp.server.mcpserver import MCPServer

from src.gamification.engine import claim_daily_mission, get_athlete_gamification
from src.storage.factory import get_storage_engine
from src.tools.analytics import analyze_activity_efficiency, analyze_activity_stages
from src.tools.etl_tool import sync_biometric_data
from src.tools.historical_biometrics import (
    compare_shoe_biomechanics,
    query_macro_load_history,
)
from src.tools.memory_manager import save_semantic_memory
from src.tools.nutrition_modeler import assess_glycogen_readiness
from src.tools.predictive_modeler import (
    calculate_critical_power_and_w_prime,
    project_training_impact,
)
from src.tools.profile_manager import (
    get_sport_zones,
    log_health_status,
    update_user_zones,
)
from src.tools.research_assistant import search_exercise_science
from src.tools.retriever import invalidate_retriever_cache, retrieve_biometric_data
from src.utils.athlete import get_active_athlete_id, load_athlete_config

log = logging.getLogger(__name__)

mcp_server = MCPServer("Biometric AI Coach")

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,128}$")
_VALID_GROUP_BY: frozenset[str] = frozenset({"weekly", "monthly"})
_VALID_SPORTS: frozenset[str] = frozenset({"running", "cycling", "swimming"})
_VALID_MEMORY_TYPES: frozenset[str] = frozenset(
    {"fact", "preference", "injury", "goal", "constraint", "nutrition"}
)


def _json_error(code: str, detail: str) -> str:
    return json.dumps({"error": code, "detail": detail})


def _resolve_athlete_id(user_id: str | None) -> str:
    candidate = (user_id or get_active_athlete_id()).strip()
    if candidate in {".", ".."} or ".." in candidate or not _SAFE_ID_RE.fullmatch(candidate):
        raise ValueError("Invalid athlete/user identifier format.")
    return candidate


def _validate_int(value: int, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (lo <= value <= hi):
        raise ValueError(f"'{name}' must be an integer between {lo} and {hi}.")
    return value


def _validate_float(value: float, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not (lo <= value <= hi):
        raise ValueError(f"'{name}' must be a number between {lo} and {hi}.")
    return float(value)


def _validate_text(value: str | None, name: str, max_len: int, allow_empty: bool = False) -> str:
    if value is None:
        if allow_empty:
            return ""
        raise ValueError(f"'{name}' is required.")
    cleaned = value.strip()
    if not cleaned and not allow_empty:
        raise ValueError(f"'{name}' must not be empty.")
    if len(cleaned) > max_len:
        raise ValueError(f"'{name}' exceeds max length of {max_len} characters.")
    return cleaned


def _validate_choice(value: str, name: str, allowed: frozenset[str]) -> str:
    norm = value.strip().lower()
    if norm not in allowed:
        raise ValueError(f"'{name}' must be one of: {', '.join(sorted(allowed))}.")
    return norm


def _validate_zones(z1_max: int, z2_max: int, z3_max: int, z4_max: int) -> None:
    for idx, z in enumerate((z1_max, z2_max, z3_max, z4_max), start=1):
        _validate_int(z, f"z{idx}_max", 40, 230)
    if not (z1_max < z2_max < z3_max < z4_max):
        raise ValueError("Heart rate zones must satisfy z1_max < z2_max < z3_max < z4_max.")


@mcp_server.tool()
def mcp_retrieve_biometric_data(
    user_id: str | None = None,
    limit: int = 5,
    activity_type: str | None = None,
    include_telemetry: bool = False,
) -> str:
    """Retrieves biometric data, current fitness baseline, recent activities, and health status."""
    try:
        uid = _resolve_athlete_id(user_id)
        lim = _validate_int(limit, "limit", 1, 100)
        act_type = _validate_text(activity_type, "activity_type", 64, allow_empty=True) or None
        return str(
            retrieve_biometric_data.invoke(
                {
                    "user_id": uid,
                    "limit": lim,
                    "activity_type": act_type,
                    "include_telemetry": bool(include_telemetry),
                }
            )
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_analyze_activity_efficiency(activity_id: str, user_id: str | None = None) -> str:
    """Calculates advanced running/swimming efficiency metrics, cardiac drift, and biomechanics."""
    try:
        aid = _validate_text(activity_id, "activity_id", 128)
        uid = _resolve_athlete_id(user_id)
        return str(analyze_activity_efficiency.invoke({"activity_id": aid, "user_id": uid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_analyze_activity_stages(activity_id: str) -> str:
    """Analyzes lap or interval splits for an activity."""
    try:
        aid = _validate_text(activity_id, "activity_id", 128)
        return str(analyze_activity_stages.invoke({"activity_id": aid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_query_macro_load_history(
    user_id: str | None = None, group_by: str = "weekly", limit_months: int = 6
) -> str:
    """Aggregates training volume, distance, TRIMP, and session counts."""
    try:
        uid = _resolve_athlete_id(user_id)
        grp = _validate_choice(group_by, "group_by", _VALID_GROUP_BY)
        months = _validate_int(limit_months, "limit_months", 1, 36)
        return str(
            query_macro_load_history.invoke(
                {"user_id": uid, "group_by": grp, "limit_months": months}
            )
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_calculate_critical_power(user_id: str | None = None, days_back: int = 90) -> str:
    """Calculates Critical Power (CP) and W' (anaerobic work capacity) from historical efforts."""
    try:
        uid = _resolve_athlete_id(user_id)
        days = _validate_int(days_back, "days_back", 7, 365)
        return str(calculate_critical_power_and_w_prime.invoke({"user_id": uid, "days_back": days}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_project_training_impact(planned_tss: float, user_id: str | None = None) -> str:
    """Simulates acute and chronic training load (CTL/ATL/TSB) for planned workouts."""
    try:
        uid = _resolve_athlete_id(user_id)
        tss = _validate_float(planned_tss, "planned_tss", 0.0, 1000.0)
        return str(project_training_impact.invoke({"planned_tss": tss, "user_id": uid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_assess_glycogen_readiness(user_id: str | None = None) -> str:
    """Estimates muscle glycogen depletion and carbohydrate replenishment requirements."""
    try:
        uid = _resolve_athlete_id(user_id)
        return str(assess_glycogen_readiness.invoke({"user_id": uid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_compare_shoe_biomechanics(shoe_1: str, shoe_2: str, user_id: str | None = None) -> str:
    """Compares cadence, ground contact time, and efficiency between shoe models."""
    try:
        uid = _resolve_athlete_id(user_id)
        s1 = _validate_text(shoe_1, "shoe_1", 128)
        s2 = _validate_text(shoe_2, "shoe_2", 128)
        return str(compare_shoe_biomechanics.invoke({"shoe_1": s1, "shoe_2": s2, "user_id": uid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_search_exercise_science(query: str) -> str:
    """Searches exercise physiology knowledge base using semantic vector search."""
    try:
        q = _validate_text(query, "query", 500)
        return str(search_exercise_science.invoke({"query": q}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_log_health_status(
    feeling: str,
    notes: str | None = None,
    fatigue_level: int | None = None,
    injury_notes: str | None = None,
    status_date: str | None = None,
    user_id: str | None = None,
) -> str:
    """Logs daily subjective health status, fatigue, soreness, and injury status."""
    try:
        uid = _resolve_athlete_id(user_id)
        clean_feeling = _validate_text(feeling, "feeling", 64)
        clean_notes = _validate_text(notes, "notes", 500, allow_empty=True) or None
        clean_injury = _validate_text(injury_notes, "injury_notes", 500, allow_empty=True) or None
        clean_fatigue = (
            _validate_int(fatigue_level, "fatigue_level", 1, 10)
            if fatigue_level is not None
            else None
        )
        return str(
            log_health_status.invoke(
                {
                    "feeling": clean_feeling,
                    "notes": clean_notes,
                    "fatigue_level": clean_fatigue,
                    "injury_notes": clean_injury,
                    "status_date": status_date,
                    "user_id": uid,
                }
            )
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_update_user_zones(
    z1_max: int, z2_max: int, z3_max: int, z4_max: int, user_id: str | None = None
) -> str:
    """Updates heart rate training zones (Z1 - Z5)."""
    try:
        uid = _resolve_athlete_id(user_id)
        _validate_zones(z1_max, z2_max, z3_max, z4_max)
        return str(
            update_user_zones.invoke(
                {
                    "z1_max": z1_max,
                    "z2_max": z2_max,
                    "z3_max": z3_max,
                    "z4_max": z4_max,
                    "user_id": uid,
                }
            )
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_get_sport_zones(sport: str = "running", user_id: str | None = None) -> str:
    """Retrieves sport-specific zones for running, cycling, or swimming."""
    try:
        uid = _resolve_athlete_id(user_id)
        clean_sport = _validate_choice(sport, "sport", _VALID_SPORTS)
        return str(get_sport_zones.invoke({"sport": clean_sport, "user_id": uid}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_save_semantic_memory(
    user_id: str,
    memory_type: str,
    memory_text: str,
    source_session_id: str | None = None,
    confidence_score: float = 1.0,
) -> str:
    """Saves user preference, constraint, or coaching memory nugget."""
    try:
        uid = _resolve_athlete_id(user_id)
        mtype = _validate_choice(memory_type, "memory_type", _VALID_MEMORY_TYPES)
        mtext = _validate_text(memory_text, "memory_text", 1000)
        conf = _validate_float(confidence_score, "confidence_score", 0.0, 1.0)
        return str(
            save_semantic_memory.invoke(
                {
                    "user_id": uid,
                    "memory_type": mtype,
                    "memory_text": mtext,
                    "source_session_id": source_session_id,
                    "confidence_score": conf,
                }
            )
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_sync_biometric_data(user_id: str | None = None, days_back: int = 3) -> str:
    """Triggers biometric sync from configured watch provider (Garmin/Fitbit)."""
    try:
        uid = _resolve_athlete_id(user_id)
        days = _validate_int(days_back, "days_back", 1, 90)
        return str(sync_biometric_data.invoke({"user_id": uid, "days_back": days}))
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_get_gamification_status(user_id: str | None = None) -> str:
    """Returns athlete XP, level, RPG rank, streak, freeze shields, badges, and quests."""
    try:
        uid = _resolve_athlete_id(user_id)
        summary = get_athlete_gamification(get_storage_engine(), uid)
        return summary.model_dump_json()
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_get_weekly_quests(user_id: str | None = None) -> str:
    """Returns the athlete's rolling 7-day quests and completion progress."""
    try:
        uid = _resolve_athlete_id(user_id)
        summary = get_athlete_gamification(get_storage_engine(), uid)
        return json.dumps({"user_id": uid, "quests": [q.model_dump() for q in summary.quests]})
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_daily_checkin(
    feeling: str,
    fatigue_level: int = 3,
    notes: str | None = None,
    injury_notes: str | None = None,
    user_id: str | None = None,
) -> str:
    """Logs a daily readiness check-in, awarding XP and updating streak & badges."""
    try:
        uid = _resolve_athlete_id(user_id)
        clean_feeling = _validate_text(feeling, "feeling", 64)
        clean_fatigue = _validate_int(fatigue_level, "fatigue_level", 1, 10)
        clean_notes = _validate_text(notes, "notes", 500, allow_empty=True) or None
        clean_injury = _validate_text(injury_notes, "injury_notes", 500, allow_empty=True) or None
        engine = get_storage_engine()
        payload: dict[str, Any] = {"feeling": clean_feeling, "fatigue_level": clean_fatigue}
        if clean_notes:
            payload["notes"] = clean_notes
        if clean_injury:
            payload["injury_notes"] = clean_injury
        checkin_date = engine.log_health_status(uid, payload)
        invalidate_retriever_cache(uid)
        summary = get_athlete_gamification(engine, uid)
        return json.dumps(
            {
                "status": "success",
                "user_id": uid,
                "checkin_date": checkin_date,
                "total_xp": summary.total_xp,
                "level": summary.level,
                "rank": summary.rank,
                "current_streak": summary.streak.current_streak,
                "newly_unlocked_badges": summary.newly_unlocked_badges,
            }
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_get_athlete_profile(user_id: str | None = None) -> str:
    """Returns declarative single-athlete configuration and stored profile summary."""
    try:
        uid = _resolve_athlete_id(user_id)
        cfg = load_athlete_config()
        profile = get_storage_engine().get_user_profile(uid) or {}
        return json.dumps({"athlete_id": uid, "config": cfg.model_dump(), "profile": profile})
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_get_readiness_brief(user_id: str | None = None) -> str:
    """Returns instant 0ms readiness verdict (0-100), false-green guard, RPG attributes, and boss mission."""
    try:
        uid = _resolve_athlete_id(user_id)
        summary = get_athlete_gamification(get_storage_engine(), uid)
        return json.dumps(
            {
                "user_id": uid,
                "level": summary.level,
                "rank": summary.rank,
                "streak": summary.streak.model_dump(),
                "readiness": summary.readiness.model_dump(),
                "attributes": summary.attributes.model_dump(),
                "boss_mission": summary.boss_mission.model_dump() if summary.boss_mission else None,
                "daily_missions": [m.model_dump() for m in summary.daily_missions],
            }
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))


@mcp_server.tool()
def mcp_claim_daily_mission(mission_id: str, user_id: str | None = None) -> str:
    """Claims a claimable daily micro-mission (daily_mobility or daily_action on recovery days)."""
    try:
        uid = _resolve_athlete_id(user_id)
        mid = _validate_text(mission_id, "mission_id", 64)
        summary, xp_awarded = claim_daily_mission(get_storage_engine(), uid, mid)
        invalidate_retriever_cache(uid)
        return json.dumps(
            {
                "status": "success",
                "user_id": uid,
                "mission_id": mid,
                "xp_awarded": xp_awarded,
                "total_xp": summary.total_xp,
                "level": summary.level,
            }
        )
    except ValueError as err:
        return _json_error("validation_error", str(err))

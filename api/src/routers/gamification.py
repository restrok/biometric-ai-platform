"""REST API endpoints for biometric gamification (XP, streaks, badges, quests, check-ins)."""

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from src.gamification.engine import get_athlete_gamification
from src.routers.web_ui import invalidate_dashboard_cache
from src.storage.factory import get_storage_engine
from src.utils.athlete import get_active_athlete_id

router = APIRouter(prefix="/api/v1/gamification", tags=["Gamification"])


class DailyCheckinPayload(BaseModel):
    """Input schema for a 1-tap daily subjective readiness check-in."""

    feeling: str = Field(..., min_length=1, max_length=64)
    fatigue_level: int = Field(default=3, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=500)
    injury_notes: str | None = Field(default=None, max_length=500)


@router.get("/summary")
async def gamification_summary(
    user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Returns full RPG gamification state (XP, level, rank, streak, badges, quests)."""
    target = user_id or get_active_athlete_id()
    summary = get_athlete_gamification(get_storage_engine(), target)
    return summary.model_dump()


@router.get("/badges")
async def gamification_badges(
    user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Returns unlocked and locked biometric achievement badges."""
    target = user_id or get_active_athlete_id()
    summary = get_athlete_gamification(get_storage_engine(), target)
    return {
        "user_id": target,
        "unlocked": summary.badges_unlocked,
        "total": summary.badges_total,
        "badges": [b.model_dump() for b in summary.badges],
    }


@router.get("/quests")
async def gamification_quests(
    user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Returns rolling 7-day biometric quests and live progress."""
    target = user_id or get_active_athlete_id()
    summary = get_athlete_gamification(get_storage_engine(), target)
    return {
        "user_id": target,
        "quests": [q.model_dump() for q in summary.quests],
    }


@router.post("/checkin")
async def gamification_checkin(
    payload: DailyCheckinPayload,
    user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Logs a daily readiness check-in, invalidates caches, and returns updated RPG state."""
    target = user_id or get_active_athlete_id()
    engine = get_storage_engine()
    checkin_date = engine.log_health_status(target, payload.model_dump(exclude_none=True))
    invalidate_dashboard_cache(target)
    summary = get_athlete_gamification(engine, target)
    return {
        "status": "success",
        "user_id": target,
        "checkin_date": checkin_date,
        "newly_unlocked_badges": summary.newly_unlocked_badges,
        "gamification": summary.model_dump(),
    }

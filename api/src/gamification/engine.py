"""Pure-domain biometric gamification engine (XP, ranks, streaks, badges, quests)."""

import math
import statistics
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from src.storage.base import StorageEngine


class BadgeStatus(BaseModel):
    """Represents one unlockable biometric achievement badge."""

    id: str
    title: str
    description: str
    category: str
    xp_reward: int
    unlocked: bool
    progress: float = Field(ge=0.0, le=1.0)
    unlocked_at: str | None = None


class WeeklyQuest(BaseModel):
    """Represents a rolling 7-day quest driven by real biometric data."""

    id: str
    title: str
    description: str
    current: float
    target: float
    unit: str
    xp_reward: int
    completed: bool
    progress: float = Field(ge=0.0, le=1.0)


class XpEvent(BaseModel):
    """Represents an individual XP reward source item for the HUD feed."""

    source: str
    label: str
    xp: int
    event_date: str | None = None


class StreakInfo(BaseModel):
    """Duolingo-style consistency streak protected by smart recovery freeze shields."""

    current_streak: int
    best_streak: int
    freeze_shields: int
    max_shields: int = 2
    active_today: bool = False


class GamificationSummary(BaseModel):
    """Full RPG-style gamification state for an athlete."""

    user_id: str
    total_xp: int
    level: int
    rank: str
    current_level_xp: int
    next_level_xp: int
    level_progress: float = Field(ge=0.0, le=1.0)
    streak: StreakInfo
    badges: list[BadgeStatus]
    badges_unlocked: int
    badges_total: int
    quests: list[WeeklyQuest]
    recent_xp_events: list[XpEvent]
    weekly_km: float
    acwr: float | None = None
    newly_unlocked_badges: list[str] = Field(default_factory=list)


def xp_threshold_for_level(level: int) -> int:
    """Cumulative XP required to reach a given level: 250 * (level - 1) * level."""
    lvl = max(1, level)
    return 250 * (lvl - 1) * lvl


def level_from_xp(total_xp: int) -> tuple[int, int, int, float]:
    """Returns (level, xp_into_level, xp_needed_for_next, progress_ratio)."""
    xp = max(0, total_xp)
    level = 1
    while xp >= xp_threshold_for_level(level + 1):
        level += 1
    floor_xp = xp_threshold_for_level(level)
    ceil_xp = xp_threshold_for_level(level + 1)
    span = max(1, ceil_xp - floor_xp)
    into = xp - floor_xp
    return level, into, span, round(min(1.0, max(0.0, into / span)), 4)


def rank_for_level(level: int) -> str:
    """Maps numeric level to an athletic RPG rank title."""
    if level <= 2:
        return "Trail Initiate"
    if level <= 4:
        return "Aerobic Scout"
    if level <= 6:
        return "Tempo Ranger"
    if level <= 9:
        return "Threshold Vanguard"
    if level <= 14:
        return "VO2 Tactician"
    return "Apex Physiologist"


def _parse_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    if len(text) >= 10:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _compute_acwr(activities: list[dict[str, Any]], today: date) -> tuple[float, float | None]:
    week_start = today - timedelta(days=6)
    chronic_start = today - timedelta(days=27)
    acute_km = 0.0
    prior_km = 0.0
    for act in activities:
        d = _parse_date(act.get("start_time"))
        dist_m = _safe_float(act.get("distance_meters")) or 0.0
        km = dist_m / 1000.0
        if d is None:
            continue
        if week_start <= d <= today:
            acute_km += km
        elif chronic_start <= d < week_start:
            prior_km += km
    weekly_km = round(acute_km, 2)
    chronic_weekly = prior_km / 3.0
    if chronic_weekly <= 0:
        return weekly_km, None
    return weekly_km, round(acute_km / chronic_weekly, 2)


def _compute_streak(
    active_dates: set[date],
    recovery_dates: set[date],
    today: date,
    prior_best: int,
    acwr: float | None,
) -> StreakInfo:
    if not active_dates:
        return StreakInfo(
            current_streak=0,
            best_streak=max(0, prior_best),
            freeze_shields=1 if (acwr is not None and acwr > 1.3) else 0,
            active_today=False,
        )

    active_today = today in active_dates
    cursor = today if active_today else (today - timedelta(days=1))
    streak = 0
    shields_used = 0
    max_shields = 2

    while cursor in active_dates or (cursor in recovery_dates and shields_used < max_shields):
        if cursor in active_dates:
            streak += 1
        else:
            shields_used += 1
        cursor -= timedelta(days=1)

    earned_shields = min(max_shields, streak // 5)
    if acwr is not None and acwr > 1.3:
        earned_shields = min(max_shields, earned_shields + 1)
    remaining_shields = max(0, earned_shields - shields_used)
    best = max(prior_best, streak)
    return StreakInfo(
        current_streak=streak,
        best_streak=best,
        freeze_shields=remaining_shields,
        max_shields=max_shields,
        active_today=active_today,
    )


def compute_gamification_summary(
    user_id: str,
    activities: list[dict[str, Any]],
    daily_physiology: list[dict[str, Any]],
    profile: dict[str, Any] | None = None,
    health_status: dict[str, Any] | None = None,
    persisted_state: dict[str, Any] | None = None,
    today: date | None = None,
) -> tuple[GamificationSummary, dict[str, Any]]:
    """Computes full RPG gamification state purely from real biometric inputs."""
    ref_today = today or date.today()
    prof = profile or {}
    prior = persisted_state or {}
    prior_best = int(prior.get("best_streak") or 0)
    prior_unlocks: dict[str, str] = dict(prior.get("badge_unlocked_at") or {})

    # Determine Zone 2 cap for aerobic bonus
    zones = prof.get("custom_zones") or {}
    z2_max = _safe_float(prof.get("custom_z2_max") or zones.get("z2_max")) or 158.0
    weekly_km_target = _safe_float(prof.get("weekly_km_target")) or 25.0

    # Gather dates & base XP events
    active_dates: set[date] = set()
    recovery_dates: set[date] = set()
    xp_events: list[XpEvent] = []
    base_xp = 0

    total_km = 0.0
    z2_runs = 0
    week_start = ref_today - timedelta(days=6)
    weekly_sessions = 0
    weekly_sleep_80 = 0

    for act in activities:
        d = _parse_date(act.get("start_time"))
        dist_m = _safe_float(act.get("distance_meters")) or 0.0
        km = dist_m / 1000.0
        total_km += km
        avg_hr = _safe_float(act.get("avg_heart_rate"))
        act_xp = 50 + min(250, int(km * 10))
        is_z2 = avg_hr is not None and 0 < avg_hr <= z2_max
        if is_z2:
            act_xp += 25
            z2_runs += 1
        base_xp += act_xp
        if d:
            active_dates.add(d)
            if week_start <= d <= ref_today:
                weekly_sessions += 1
        label = str(act.get("activity_name") or "Workout")
        if is_z2:
            label = f"{label} (Z2 Bonus)"
        xp_events.append(
            XpEvent(
                source="activity",
                label=label,
                xp=act_xp,
                event_date=d.isoformat() if d else None,
            )
        )

    hrv_values = [
        v for rec in daily_physiology if (v := _safe_float(rec.get("hrv_rmssd"))) is not None
    ]
    median_hrv = statistics.median(hrv_values) if hrv_values else None
    sleep_80_days = 0
    sleep_90_days = 0
    hrv_resilient_days = 0

    for rec in daily_physiology:
        d = _parse_date(rec.get("date"))
        sleep_score = _safe_float(rec.get("sleep_score"))
        hrv_val = _safe_float(rec.get("hrv_rmssd"))
        if sleep_score is not None:
            if sleep_score >= 70 and d:
                recovery_dates.add(d)
            if sleep_score >= 80:
                sleep_80_days += 1
                base_xp += 30
                if d:
                    active_dates.add(d)
                    if week_start <= d <= ref_today:
                        weekly_sleep_80 += 1
                xp_events.append(
                    XpEvent(
                        source="sleep",
                        label=f"Sleep Score {int(sleep_score)}",
                        xp=30,
                        event_date=d.isoformat() if d else None,
                    )
                )
            elif sleep_score >= 70:
                base_xp += 15
                if d:
                    active_dates.add(d)
                xp_events.append(
                    XpEvent(
                        source="sleep",
                        label=f"Solid Sleep {int(sleep_score)}",
                        xp=15,
                        event_date=d.isoformat() if d else None,
                    )
                )
            if sleep_score >= 90:
                sleep_90_days += 1

        if hrv_val is not None and median_hrv is not None and hrv_val >= median_hrv:
            hrv_resilient_days += 1
            base_xp += 20
            if d:
                xp_events.append(
                    XpEvent(
                        source="hrv",
                        label=f"HRV Resilient ({hrv_val:.0f} ms)",
                        xp=20,
                        event_date=d.isoformat(),
                    )
                )

    has_checkin = bool(health_status)
    if has_checkin and health_status is not None:
        checkin_date = _parse_date(health_status.get("date"))
        if checkin_date:
            active_dates.add(checkin_date)
        base_xp += 25
        xp_events.append(
            XpEvent(
                source="checkin",
                label=f"Check-in: {health_status.get('feeling', 'Logged')}",
                xp=25,
                event_date=checkin_date.isoformat() if checkin_date else None,
            )
        )

    weekly_km, acwr = _compute_acwr(activities, ref_today)
    streak = _compute_streak(active_dates, recovery_dates, ref_today, prior_best, acwr)

    # Weekly quests (rolling 7 days)
    quests = [
        WeeklyQuest(
            id="quest_weekly_volume",
            title="Weekly Volume",
            description=f"Log {weekly_km_target:.0f} km in the last 7 days.",
            current=weekly_km,
            target=weekly_km_target,
            unit="km",
            xp_reward=150,
            completed=weekly_km >= weekly_km_target,
            progress=round(min(1.0, weekly_km / max(1.0, weekly_km_target)), 4),
        ),
        WeeklyQuest(
            id="quest_recovery_discipline",
            title="Recovery Discipline",
            description="Hit sleep score ≥ 80 on 4 nights this week.",
            current=float(weekly_sleep_80),
            target=4.0,
            unit="nights",
            xp_reward=120,
            completed=weekly_sleep_80 >= 4,
            progress=round(min(1.0, weekly_sleep_80 / 4.0), 4),
        ),
        WeeklyQuest(
            id="quest_session_consistency",
            title="Session Consistency",
            description="Complete 3 logged sessions this week.",
            current=float(weekly_sessions),
            target=3.0,
            unit="sessions",
            xp_reward=100,
            completed=weekly_sessions >= 3,
            progress=round(min(1.0, weekly_sessions / 3.0), 4),
        ),
    ]
    quest_xp = sum(q.xp_reward for q in quests if q.completed)
    for q in quests:
        if q.completed:
            xp_events.append(
                XpEvent(
                    source="quest",
                    label=f"Quest Complete: {q.title}",
                    xp=q.xp_reward,
                    event_date=ref_today.isoformat(),
                )
            )

    # 11 Biometric Badges
    sweet_spot = acwr is not None and 0.8 <= acwr <= 1.3
    badge_specs: list[tuple[str, str, str, str, int, float]] = [
        (
            "first_stride",
            "First Stride",
            "Log your first biometric activity.",
            "milestone",
            75,
            min(1.0, len(activities) / 1.0),
        ),
        (
            "consistency_3d",
            "3-Day Ignition",
            "Reach a 3-day active/recovery streak.",
            "streak",
            75,
            min(1.0, streak.best_streak / 3.0),
        ),
        (
            "iron_week",
            "Iron Week",
            "Reach a 7-day active/recovery streak.",
            "streak",
            150,
            min(1.0, streak.best_streak / 7.0),
        ),
        (
            "sleep_monk",
            "Sleep Monk",
            "Log 5 nights with sleep score ≥ 80.",
            "recovery",
            100,
            min(1.0, sleep_80_days / 5.0),
        ),
        (
            "sleep_elite",
            "Sleep Sovereign",
            "Achieve a sleep score ≥ 90.",
            "recovery",
            125,
            min(1.0, sleep_90_days / 1.0),
        ),
        (
            "aerobic_architect",
            "Aerobic Architect",
            "Complete 3 runs inside Zone 2.",
            "training",
            125,
            min(1.0, z2_runs / 3.0),
        ),
        (
            "sweet_spot_guardian",
            "Sweet Spot Guardian",
            "Keep ACWR between 0.8 and 1.3.",
            "training",
            125,
            1.0 if sweet_spot else 0.0,
        ),
        (
            "distance_25k",
            "25K Explorer",
            "Accumulate 25 km of logged distance.",
            "volume",
            100,
            min(1.0, total_km / 25.0),
        ),
        (
            "distance_50k",
            "50K Endurance",
            "Accumulate 50 km of logged distance.",
            "volume",
            150,
            min(1.0, total_km / 50.0),
        ),
        (
            "hrv_resilient",
            "HRV Resilient",
            "Maintain HRV ≥ median on 5 days.",
            "recovery",
            100,
            min(1.0, hrv_resilient_days / 5.0),
        ),
        (
            "mindful_athlete",
            "Mindful Athlete",
            "Log a daily subjective check-in.",
            "mindset",
            75,
            1.0 if has_checkin else 0.0,
        ),
    ]

    now_iso = datetime.now(UTC).isoformat()
    updated_unlocks = dict(prior_unlocks)
    newly_unlocked: list[str] = []
    badges: list[BadgeStatus] = []
    badge_xp = 0

    for bid, title, desc, cat, reward, prog in badge_specs:
        unlocked = prog >= 1.0
        unlocked_at: str | None = None
        if unlocked:
            badge_xp += reward
            if bid in updated_unlocks:
                unlocked_at = updated_unlocks[bid]
            else:
                unlocked_at = now_iso
                updated_unlocks[bid] = unlocked_at
                newly_unlocked.append(bid)
            xp_events.append(
                XpEvent(
                    source="badge",
                    label=f"Badge: {title}",
                    xp=reward,
                    event_date=unlocked_at[:10],
                )
            )
        badges.append(
            BadgeStatus(
                id=bid,
                title=title,
                description=desc,
                category=cat,
                xp_reward=reward,
                unlocked=unlocked,
                progress=round(prog, 4),
                unlocked_at=unlocked_at,
            )
        )

    total_xp = base_xp + quest_xp + badge_xp
    level, into_xp, needed_xp, lvl_prog = level_from_xp(total_xp)
    xp_events.sort(key=lambda e: e.event_date or "", reverse=True)

    summary = GamificationSummary(
        user_id=user_id,
        total_xp=total_xp,
        level=level,
        rank=rank_for_level(level),
        current_level_xp=into_xp,
        next_level_xp=needed_xp,
        level_progress=lvl_prog,
        streak=streak,
        badges=badges,
        badges_unlocked=sum(1 for b in badges if b.unlocked),
        badges_total=len(badges),
        quests=quests,
        recent_xp_events=xp_events[:12],
        weekly_km=weekly_km,
        acwr=acwr,
        newly_unlocked_badges=newly_unlocked,
    )
    new_persisted_state: dict[str, Any] = {
        "best_streak": streak.best_streak,
        "badge_unlocked_at": updated_unlocks,
        "total_xp": total_xp,
        "level": level,
    }
    return summary, new_persisted_state


def get_athlete_gamification(
    engine: "StorageEngine",
    user_id: str,
    today: date | None = None,
) -> GamificationSummary:
    """Loads live biometric records, calculates gamification state, and persists metadata."""
    profile = engine.get_user_profile(user_id) or {}
    activities = engine.get_recent_activities(user_id, limit=120)
    daily_physio = engine.get_daily_physiology(user_id, days=30)
    health_status = engine.get_health_status(user_id)
    prior_state = engine.get_gamification_state(user_id)

    summary, new_state = compute_gamification_summary(
        user_id=user_id,
        activities=activities,
        daily_physiology=daily_physio,
        profile=profile,
        health_status=health_status,
        persisted_state=prior_state,
        today=today,
    )
    engine.save_gamification_state(user_id, new_state)
    return summary

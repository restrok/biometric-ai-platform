"""Pure-domain biometric gamification engine (XP, ranks, readiness, attributes, missions)."""

import math
import statistics
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from src.storage.base import StorageEngine

CLAIMABLE_MISSION_IDS: frozenset[str] = frozenset({"daily_mobility", "daily_action"})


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


class DailyMission(BaseModel):
    """Represents a daily micro-mission claimable once per day."""

    id: str
    title: str
    description: str
    xp_reward: int
    completed: bool
    claimable: bool
    claimed_today: bool


class ReadinessAssessment(BaseModel):
    """Deterministic 0ms daily readiness verdict with Body Battery false-green guard."""

    score: int = Field(ge=0, le=100)
    status: Literal["PEAK READY", "BASE ONLY", "RECOVER"]
    headline: str
    recommendation: str
    false_green_battery: bool = False
    signals: list[str] = Field(default_factory=list)


class AthleteAttributes(BaseModel):
    """5-axis sports RPG attributes (0–99) derived from real biometric records."""

    aerobic: int = Field(ge=0, le=99)
    power: int = Field(ge=0, le=99)
    recovery: int = Field(ge=0, le=99)
    sleep: int = Field(ge=0, le=99)
    discipline: int = Field(ge=0, le=99)


class BossMission(BaseModel):
    """Countdown card anchored to the athlete's primary active goal."""

    title: str
    target_date: str | None = None
    days_left: int | None = None
    vo2max: float | None = None
    weekly_km: float = 0.0
    weekly_km_target: float = 25.0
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
    readiness: ReadinessAssessment
    attributes: AthleteAttributes
    boss_mission: BossMission | None = None
    daily_missions: list[DailyMission] = Field(default_factory=list)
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


def _clamp_stat(val: float) -> int:
    return max(0, min(99, int(round(val))))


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


def _compute_readiness(
    daily_physiology: list[dict[str, Any]],
    acwr: float | None,
) -> ReadinessAssessment:
    latest = daily_physiology[0] if daily_physiology else {}
    hrv_vals = [
        v for r in daily_physiology if (v := _safe_float(r.get("hrv_rmssd"))) is not None and v > 0
    ]
    rhr_vals = [
        v
        for r in daily_physiology
        if (v := _safe_float(r.get("resting_heart_rate"))) is not None and v > 0
    ]
    sleep_vals = [
        v for r in daily_physiology if (v := _safe_float(r.get("sleep_score"))) is not None
    ]

    latest_hrv = _safe_float(latest.get("hrv_rmssd"))
    latest_rhr = _safe_float(latest.get("resting_heart_rate"))
    latest_sleep = _safe_float(latest.get("sleep_score"))
    latest_bb = _safe_float(latest.get("body_battery_end_of_day"))
    if latest_bb is None:
        latest_bb = _safe_float(latest.get("body_battery_max"))
    latest_steps = _safe_float(latest.get("total_steps"))

    median_hrv = statistics.median(hrv_vals) if hrv_vals else None
    median_rhr = statistics.median(rhr_vals) if rhr_vals else None

    score = 72.0
    signals: list[str] = []

    if latest_hrv is not None and median_hrv and median_hrv > 0:
        ratio = latest_hrv / median_hrv
        if latest_hrv < 36.0:
            score -= 18.0
            signals.append(f"HRV {latest_hrv:.0f} ms below 36 ms floor")
        elif ratio < 0.88:
            score -= 12.0
            signals.append(f"HRV {latest_hrv:.0f} ms below median ({median_hrv:.0f})")
        elif ratio >= 1.05:
            score += 10.0
            signals.append(f"HRV {latest_hrv:.0f} ms above median ({median_hrv:.0f})")
        else:
            signals.append(f"HRV {latest_hrv:.0f} ms steady")

    if latest_sleep is not None:
        if latest_sleep >= 85:
            score += 12.0
            signals.append(f"Sleep score {latest_sleep:.0f}/100 (strong)")
        elif latest_sleep >= 70:
            score += 4.0
            signals.append(f"Sleep score {latest_sleep:.0f}/100 (ok)")
        elif latest_sleep < 60:
            score -= 14.0
            signals.append(f"Sleep score {latest_sleep:.0f}/100 (fragmented)")
        else:
            score -= 6.0
            signals.append(f"Sleep score {latest_sleep:.0f}/100 (fair)")
    elif sleep_vals:
        signals.append(f"Recent sleep avg {statistics.mean(sleep_vals):.0f}/100")

    if latest_rhr is not None and median_rhr is not None:
        delta_rhr = latest_rhr - median_rhr
        if delta_rhr >= 5:
            score -= 12.0
            signals.append(f"RHR +{delta_rhr:.0f} bpm vs median")
        elif delta_rhr >= 3:
            score -= 6.0
            signals.append(f"RHR +{delta_rhr:.0f} bpm vs median")
        elif delta_rhr <= -2:
            score += 5.0
            signals.append(f"RHR {delta_rhr:.0f} bpm (well recovered)")

    if acwr is not None:
        if acwr > 1.5:
            score -= 18.0
            signals.append(f"ACWR {acwr:.2f} red zone (>1.5)")
        elif acwr > 1.3:
            score -= 10.0
            signals.append(f"ACWR {acwr:.2f} elevated (>1.3)")
        elif 0.8 <= acwr <= 1.3:
            score += 6.0
            signals.append(f"ACWR {acwr:.2f} sweet spot")

    false_green = (
        latest_bb is not None
        and latest_steps is not None
        and latest_bb >= 70.0
        and latest_steps < 3000.0
    )
    if false_green:
        score -= 8.0
        signals.append(f"Body Battery false-green ({latest_bb:.0f} with {latest_steps:.0f} steps)")

    final_score = max(5, min(100, int(round(score))))
    if final_score >= 75:
        status: Literal["PEAK READY", "BASE ONLY", "RECOVER"] = "PEAK READY"
        headline = "Green light — prime for quality or key mileage."
        rec = "Run planned session or progress aerobic volume."
    elif final_score >= 50:
        status = "BASE ONLY"
        headline = "Moderate readiness — keep effort aerobic (Z1/Z2)."
        rec = "Stick to easy Z2 base; skip high-intensity intervals today."
    else:
        status = "RECOVER"
        headline = "Autonomic strain detected — prioritize recovery."
        rec = "Full rest or 20–30m Z1 shakeout. Dynamic warmup + post-run cover-up if outdoors in shorts."

    return ReadinessAssessment(
        score=final_score,
        status=status,
        headline=headline,
        recommendation=rec,
        false_green_battery=false_green,
        signals=signals[:5],
    )


def _compute_attributes(
    activities: list[dict[str, Any]],
    daily_physiology: list[dict[str, Any]],
    weekly_km: float,
    weekly_km_target: float,
    z2_runs: int,
    streak: int,
    acwr: float | None,
) -> AthleteAttributes:
    vo2_vals = [v for a in activities if (v := _safe_float(a.get("vo2max"))) is not None and v > 0]
    power_vals = [
        v for a in activities if (v := _safe_float(a.get("avg_power"))) is not None and v > 0
    ]
    hrv_vals = [
        v for r in daily_physiology if (v := _safe_float(r.get("hrv_rmssd"))) is not None and v > 0
    ]
    sleep_vals = [
        v for r in daily_physiology if (v := _safe_float(r.get("sleep_score"))) is not None
    ]

    aerobic_base = 35.0 + min(35.0, (weekly_km / max(1.0, weekly_km_target)) * 30.0)
    aerobic = _clamp_stat(aerobic_base + min(24.0, z2_runs * 6.0))

    if vo2_vals or power_vals:
        vo2_part = min(45.0, ((vo2_vals[0] if vo2_vals else 40.0) - 28.0) * 1.6)
        pwr_part = min(45.0, ((power_vals[0] if power_vals else 180.0) - 100.0) * 0.22)
        power = _clamp_stat(18.0 + vo2_part + pwr_part)
    else:
        power = _clamp_stat(30.0 + min(30.0, len(activities) * 2.5))

    recovery = _clamp_stat(
        40.0 + min(52.0, (statistics.mean(hrv_vals) if hrv_vals else 35.0) * 0.85)
    )
    sleep = _clamp_stat(statistics.mean(sleep_vals) if sleep_vals else 55.0)

    disc_base = 30.0 + min(45.0, streak * 6.0)
    if acwr is not None and 0.8 <= acwr <= 1.3:
        disc_base += 18.0
    discipline = _clamp_stat(disc_base)

    return AthleteAttributes(
        aerobic=aerobic,
        power=power,
        recovery=recovery,
        sleep=sleep,
        discipline=discipline,
    )


def _compute_boss_mission(
    goals: list[dict[str, Any]] | None,
    activities: list[dict[str, Any]],
    weekly_km: float,
    weekly_km_target: float,
    today: date,
) -> BossMission | None:
    if not goals:
        return None
    primary = goals[0]
    title = str(primary.get("description") or primary.get("goal_type") or "Season Target").strip()
    t_date = _parse_date(primary.get("target_date"))
    days_left = (t_date - today).days if t_date is not None else None
    vo2_vals = [v for a in activities if (v := _safe_float(a.get("vo2max"))) is not None and v > 0]
    progress = round(min(1.0, weekly_km / max(1.0, weekly_km_target)), 4)
    return BossMission(
        title=title,
        target_date=t_date.isoformat() if t_date is not None else None,
        days_left=days_left,
        vo2max=round(vo2_vals[0], 1) if vo2_vals else None,
        weekly_km=weekly_km,
        weekly_km_target=weekly_km_target,
        progress=progress,
    )


def compute_gamification_summary(
    user_id: str,
    activities: list[dict[str, Any]],
    daily_physiology: list[dict[str, Any]],
    profile: dict[str, Any] | None = None,
    health_status: dict[str, Any] | None = None,
    persisted_state: dict[str, Any] | None = None,
    goals: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> tuple[GamificationSummary, dict[str, Any]]:
    """Computes full RPG gamification state purely from real biometric inputs."""
    ref_today = today or date.today()
    prof = profile or {}
    prior = persisted_state or {}
    prior_best = int(prior.get("best_streak") or 0)
    prior_unlocks: dict[str, str] = dict(prior.get("badge_unlocked_at") or {})
    claimed_missions_map: dict[str, list[str]] = {
        str(k): [str(m) for m in v]
        for k, v in dict(prior.get("claimed_missions") or {}).items()
        if isinstance(v, list)
    }

    zones = prof.get("custom_zones") or {}
    z2_max = _safe_float(prof.get("custom_z2_max") or zones.get("z2_max")) or 158.0
    weekly_km_target = _safe_float(prof.get("weekly_km_target")) or 25.0

    active_dates: set[date] = set()
    recovery_dates: set[date] = set()
    xp_events: list[XpEvent] = []
    base_xp = 0

    total_km = 0.0
    z2_runs = 0
    week_start = ref_today - timedelta(days=6)
    weekly_sessions = 0
    weekly_sleep_80 = 0
    trained_today = False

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
            if d == ref_today:
                trained_today = True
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
        steps_val = _safe_float(rec.get("total_steps")) or 0.0
        # Count valid synced telemetry days toward active streak continuity
        if d and (hrv_val is not None or sleep_score is not None or steps_val >= 1000):
            active_dates.add(d)

        if sleep_score is not None:
            if sleep_score >= 70 and d:
                recovery_dates.add(d)
            if sleep_score >= 80:
                sleep_80_days += 1
                base_xp += 30
                if d and week_start <= d <= ref_today:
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
                        event_date=d.isoformat() if d else None,
                    )
                )

    has_checkin = bool(health_status)
    checked_in_today = False
    if has_checkin and health_status is not None:
        checkin_date = _parse_date(health_status.get("date"))
        if checkin_date:
            active_dates.add(checkin_date)
            checked_in_today = checkin_date == ref_today
        base_xp += 25
        xp_events.append(
            XpEvent(
                source="checkin",
                label=f"Check-in: {health_status.get('feeling', 'Logged')}",
                xp=25,
                event_date=checkin_date.isoformat() if checkin_date else None,
            )
        )

    # Award XP for claimed daily micro-missions across persisted history
    mission_xp_lookup = {"daily_mobility": 20, "daily_action": 35}
    mission_xp = 0
    for m_date, m_ids in claimed_missions_map.items():
        for mid in set(m_ids):
            pts = mission_xp_lookup.get(mid, 0)
            if pts > 0:
                mission_xp += pts
                xp_events.append(
                    XpEvent(
                        source="mission",
                        label=f"Daily Mission: {mid.replace('daily_', '').title()}",
                        xp=pts,
                        event_date=m_date,
                    )
                )

    weekly_km, acwr = _compute_acwr(activities, ref_today)
    streak = _compute_streak(active_dates, recovery_dates, ref_today, prior_best, acwr)
    readiness = _compute_readiness(daily_physiology, acwr)
    attributes = _compute_attributes(
        activities=activities,
        daily_physiology=daily_physiology,
        weekly_km=weekly_km,
        weekly_km_target=weekly_km_target,
        z2_runs=z2_runs,
        streak=streak.current_streak,
        acwr=acwr,
    )
    boss_mission = _compute_boss_mission(goals, activities, weekly_km, weekly_km_target, ref_today)

    today_key = ref_today.isoformat()
    claimed_today_set = set(claimed_missions_map.get(today_key, []))
    mobility_claimed = "daily_mobility" in claimed_today_set
    action_claimed = "daily_action" in claimed_today_set
    is_recovery_day = readiness.score < 65

    daily_missions = [
        DailyMission(
            id="daily_checkin",
            title="Morning Check-In",
            description="Log mood & fatigue in 1 tap.",
            xp_reward=25,
            completed=checked_in_today,
            claimable=False,
            claimed_today=checked_in_today,
        ),
        DailyMission(
            id="daily_mobility",
            title="10m Mobility / Warmup",
            description="Dynamic warmup or hips/calves reset.",
            xp_reward=20,
            completed=mobility_claimed,
            claimable=not mobility_claimed,
            claimed_today=mobility_claimed,
        ),
        DailyMission(
            id="daily_action",
            title="Smart Recovery Protocol" if is_recovery_day else "Key Session / Easy Base",
            description=(
                "Respect low readiness: rest, walk, or easy Z1."
                if is_recovery_day
                else "Complete a logged run or cross-training session."
            ),
            xp_reward=35,
            completed=trained_today or action_claimed,
            claimable=(is_recovery_day and not trained_today and not action_claimed),
            claimed_today=action_claimed,
        ),
    ]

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
                    event_date=today_key,
                )
            )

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

    total_xp = base_xp + mission_xp + quest_xp + badge_xp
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
        readiness=readiness,
        attributes=attributes,
        boss_mission=boss_mission,
        daily_missions=daily_missions,
        newly_unlocked_badges=newly_unlocked,
    )
    new_persisted_state: dict[str, Any] = {
        "best_streak": streak.best_streak,
        "badge_unlocked_at": updated_unlocks,
        "claimed_missions": claimed_missions_map,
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
    goals = engine.get_user_goals(user_id)
    prior_state = engine.get_gamification_state(user_id)

    summary, new_state = compute_gamification_summary(
        user_id=user_id,
        activities=activities,
        daily_physiology=daily_physio,
        profile=profile,
        health_status=health_status,
        persisted_state=prior_state,
        goals=goals,
        today=today,
    )
    engine.save_gamification_state(user_id, new_state)
    return summary


def claim_daily_mission(
    engine: "StorageEngine",
    user_id: str,
    mission_id: str,
    today: date | None = None,
) -> tuple[GamificationSummary, int]:
    """Marks a claimable daily mission as claimed for today and returns (summary, xp_awarded)."""
    if mission_id not in CLAIMABLE_MISSION_IDS:
        raise ValueError(
            f"Mission '{mission_id}' cannot be claimed directly. Allowed: {sorted(CLAIMABLE_MISSION_IDS)}"
        )

    ref_today = today or date.today()
    today_key = ref_today.isoformat()
    current = get_athlete_gamification(engine, user_id, today=ref_today)
    target = next((m for m in current.daily_missions if m.id == mission_id), None)
    if target is None:
        raise ValueError(f"Unknown mission '{mission_id}'.")
    if target.claimed_today or target.completed:
        return current, 0
    if not target.claimable:
        raise ValueError(f"Mission '{mission_id}' is not currently claimable.")

    persisted = dict(engine.get_gamification_state(user_id) or {})
    claimed_map: dict[str, list[str]] = {
        str(k): [str(m) for m in v]
        for k, v in dict(persisted.get("claimed_missions") or {}).items()
        if isinstance(v, list)
    }
    today_list = list(claimed_map.get(today_key, []))
    if mission_id not in today_list:
        today_list.append(mission_id)
    claimed_map[today_key] = today_list
    persisted["claimed_missions"] = claimed_map
    engine.save_gamification_state(user_id, persisted)

    updated = get_athlete_gamification(engine, user_id, today=ref_today)
    return updated, target.xp_reward

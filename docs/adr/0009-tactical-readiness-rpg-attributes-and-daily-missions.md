# 0009: Tactical Readiness Score, RPG Attributes, Boss Mission & Daily Micro-Missions

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #11
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

Loop #4 introduced foundational XP, ranks, streaks, badges, and weekly quests, yet opening the HUD still lacked:
1. An **instant 0 ms daily decision** (*"Can I push hard today, keep it easy, or rest?"*) incorporating the athlete's Body Battery false-green guard (`BB >= 70` with `< 3,000` steps).
2. A **sports-RPG character sheet** translating raw Garmin biometrics into 5 legible attributes (`AER`, `PWR`, `REC`, `SLP`, `DSC`).
3. A **Boss Mission** countdown tied directly to the athlete's active goal (e.g., sub-50 10K).
4. **Interactive daily micro-missions** that reward both consistency and smart recovery days with immediate XP claiming.
5. Accurate **multi-day synced streaks**: previously, only workouts, `sleep_score >= 70`, and check-ins counted, showing `1d` even when Garmin synced daily physiology continuously.

## Decision

Extend the pure-domain gamification engine (`api/src/gamification/engine.py`) with zero new dependencies:

1. **`ReadinessAssessment` (`0–100`):** Deterministic blend of HRV vs 14-day median (floor 36 ms), Sleep Score, RHR delta vs median, ACWR guard (`> 1.3` / `> 1.5`), and **Body Battery False-Green Guard** (`body_battery_end_of_day >= 70` and `total_steps < 3000`). Thresholds: `>= 75` `PEAK READY`, `50–74` `BASE ONLY`, `< 50` `RECOVER`.
2. **`AthleteAttributes` (`0–99`):** 5 stats computed from real biometric data: `aerobic`, `power`, `recovery`, `sleep`, `discipline`.
3. **`BossMission`:** Derived from `goals[0]` with `days_left`, latest `vo2max`, and weekly volume progress.
4. **`DailyMission` (3 per day, claimable & persisted):**
   - `daily_checkin` (`Morning Check-In`, `+25 XP`, auto-completed on check-in today).
   - `daily_mobility` (`10m Mobility / Warmup`, `+20 XP`, 1-tap claimable once per day).
   - `daily_action` (`Train or Smart Recovery`, `+35 XP`, auto-completed if workout logged today; otherwise 1-tap claimable as smart recovery when `readiness.score < 65`).
   - Claimed missions persist under `persisted_state["claimed_missions"][YYYY-MM-DD]` in SQLite/Firestore.
5. **Synced-Day Streak Fix:** Days with real daily physiology sync (`hrv_rmssd` or `sleep_score` or `total_steps >= 1000`) count toward active streak continuity alongside activities and check-ins.
6. **REST + MCP Exposure:**
   - `POST /api/v1/gamification/missions/{mission_id}/claim`
   - MCP tools `mcp_get_readiness_brief` and `mcp_claim_daily_mission` (**20 MCP tools total**).

## Consequences

### Positive
- Athletes get an instant 0 ms readiness verdict before invoking any LLM.
- Daily micro-missions and RPG attributes make the platform genuinely fun and tactile to open every morning.
- All new fields are additive and 100% backward compatible with existing API consumers.

### Negative
- Slightly larger JSON payload for `/api/v1/gamification/summary` (+~1 KB).

### Mitigations
- Payload remains tiny (< 6 KB uncompressed) and piggybacks on `/dashboard/data` with zero extra database round-trips.

## Verification

- Updated `api/tests/test_gamification.py` and `api/tests/test_mcp_server.py`.
- Full check suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`).

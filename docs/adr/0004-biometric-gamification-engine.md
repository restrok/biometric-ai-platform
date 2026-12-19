# 0004: Biometric Gamification Engine

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #4
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

The platform exposes accurate physiology metrics, yet day-to-day engagement feels flat and purely diagnostic. To turn endurance consistency, sleep quality, and smart recovery into a rewarding loop (Duolingo / sports RPG style), we need game mechanics driven strictly by **real biometric data**—never synthetic vanity numbers—and decoupled from HTTP/UI frameworks.

## Decision

Introduce a pure-domain **Biometric Gamification Engine** (`api/src/gamification/engine.py`) with lightweight SQLite persistence and REST endpoints:

1. **Level & RPG Rank Curve:**
   - Threshold formula: `xp_threshold_for_level(level) = 250 * (level - 1) * level`.
   - Ranks: `Trail Initiate` (L1–2), `Aerobic Scout` (L3–4), `Tempo Ranger` (L5–6), `Threshold Vanguard` (L7–9), `VO2 Tactician` (L10–14), `Apex Physiologist` (L15+).
2. **Real-Data XP Sources:**
   - Activities: `+50` base + `min(250, int(km * 10))` distance bonus + `+25` Zone 2 aerobic discipline bonus when `avg_heart_rate <= z2_max`.
   - Sleep: `+30` XP for `sleep_score >= 80`, `+15` XP for `70–79`.
   - HRV resilience: `+20` XP per day `hrv_rmssd >= median_hrv` across the tracked window.
   - Daily check-in: `+25` XP when subjective health status is logged.
   - Completed weekly quests (`+100` to `+150` XP) and unlocked badges (`+75` to `+150` XP).
3. **Streaks with Smart Recovery Freeze Shields:**
   - Consecutive active days across logged activities, sleep/physiology records, or health check-ins.
   - Up to `2` Freeze Shields earned every 5 consecutive active days (or granted on smart recovery days where `sleep_score >= 70` or `acwr > 1.3`), protecting the athlete's streak during intentional rest rather than rewarding overtraining.
4. **11 Biometric Badges & 3 Weekly Quests:**
   - Badges: `first_stride`, `consistency_3d`, `iron_week`, `sleep_monk`, `sleep_elite`, `aerobic_architect`, `sweet_spot_guardian`, `distance_25k`, `distance_50k`, `hrv_resilient`, `mindful_athlete`.
   - Weekly Quests (7-day rolling window): *Weekly Volume* (`weekly_km_target`, `+150 XP`), *Recovery Discipline* (`4 nights >= 80`, `+120 XP`), *Session Consistency* (`3 sessions`, `+100 XP`).
5. **Persistence & API:**
   - Add default `get_gamification_state` / `save_gamification_state` hooks to `StorageEngine` and a `gamification_state` SQLite table in `LocalStorageEngine` (included in `delete_user_data`).
   - Persist `best_streak` and first-seen `badge_unlocked_at` timestamps without duplicating raw telemetry.
   - Expose `/api/v1/gamification/{summary,badges,quests,checkin}` and embed `"gamification"` inside `/dashboard/data`.

## Consequences

### Positive
- 100% pure, deterministic, unit-testable domain logic using stdlib + Pydantic.
- Rewards both training consistency and biological recovery (never penalizes smart deload days).
- Zero new third-party dependencies.

### Negative
- Cloud `GCPStorageEngine` uses default no-op persistence hooks until a Firestore collection is added (in-memory computation still works accurately from live telemetry).

### Mitigations
- Default `StorageEngine` hooks compute full XP, levels, streaks, quests, and badges directly from activities and daily physiology even without persisted state.

## Verification

- Comprehensive tests in `api/tests/test_gamification.py` covering XP/level math, rank progression, streak & freeze shields, badge unlocks, weekly quests, SQLite persistence, and all 4 REST endpoints.
- Full verification suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`, `pre-commit`).

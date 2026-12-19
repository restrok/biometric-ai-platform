# 0002: Declarative Single-Athlete Mode

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #2
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

`biometric-ai-platform` is a personal sports physiology system, yet onboarding and request handling carried unnecessary multi-tenant ceremony:
- Users had to juggle `user_id` parameters across REST endpoints, setup wizards, athlete switchers, and `X-User-ID` headers.
- The proactive scheduler scanned all Garmin vault users via `get_all_garmin_user_ids()`.
- No declarative single-file configuration existed for athlete profile, HR zones, weekly volume target, or cold-weather clothing preferences.

In parallel, baseline local performance measurements captured before Loop #3 optimization show:
- `_retrieve_biometric_data_local("athlete_1", limit=5)`: **mean 45.91 ms, p95 66.97 ms** (no TTL cache, per-call DuckDB open/close).
- 3 DuckDB reads (`get_recent_activities`, `get_daily_physiology`, `query_macro_load_history`): **mean 62.65 ms, p95 69.06 ms** (Pandas `.df().to_dict()` overhead).
- LangGraph turn routing fans out unconditionally to 3 specialist LLM nodes + memory extractor (up to 5–6 LLM calls/turn; addressed in ADR-0003).

## Decision

Adopt **Declarative Single-Athlete Mode** (`SINGLE_ATHLETE_MODE=true` by default):

1. **Typed Declarative Config (`api/src/utils/athlete.py`):**
   - `AthleteZones` (monotonic validator `0 < z1 < z2 < z3 < z4 <= 230`) and `AthleteConfig` Pydantic models.
   - Loads optional JSON config from `ATHLETE_CONFIG_PATH` (default `<data_dir>/athlete.json`), overridden by `ATHLETE_ID` / `DEFAULT_USER_ID`, `ATHLETE_NAME`, and `WATCH_PROVIDER`.
   - Saves atomically with `0o600` file permissions.
   - Provides `get_active_athlete_id()` and `sync_athlete_config_to_storage()`.
   - Ships clean template `api/athlete.example.json`.
2. **Simplified Onboarding API (`GET /api/v1/athlete`, `PUT /api/v1/athlete`):**
   - `GET /api/v1/athlete` returns active `athlete_id`, `single_athlete_mode`, declarative config, stored profile, encrypted vault connection flags, and goals.
   - `PUT /api/v1/athlete` updates declarative config + SQLite profile, encrypts optional `watch_tokens_json` straight into `LocalSecureVault`, and invalidates caches.
3. **Zero-Friction Defaults:**
   - Wire `get_active_athlete_id()` into `api/main.py` (lifespan sync, proactive scheduler single-athlete shortcut, default `user_id` on `/sync`, `/chat`, `/v1/chat/completions`), `api/src/security/auth.py`, and `api/src/routers/web_ui.py` (`/dashboard`, `/dashboard/data`).
   - Preserve legacy multi-user endpoints for backward compatibility with existing tests and scripts.

## Consequences

### Positive
- One declarative JSON file + single `PUT /api/v1/athlete` replaces multi-step athlete/device onboarding.
- Eliminates unnecessary `user_id` juggling for the personal MCP-first workflow.
- Codifies physiological guardrails (monotonic HR zones, clothing preference) directly in validated config.

### Negative
- Multi-tenant deployments must explicitly set `SINGLE_ATHLETE_MODE=false`.

### Mitigations
- All legacy endpoints accepting explicit `user_id` / `X-User-ID` remain intact and tested.

## Verification

- Unit and integration tests in `api/tests/test_single_athlete.py` covering defaults, env overrides, monotonic HR zone validation, atomic `0o600` persistence, storage sync, and `GET/PUT /api/v1/athlete` including encrypted watch token storage.
- Full verification suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`, `pre-commit`).

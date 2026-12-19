# 0007: Rollback Guardrails, GCP Sleep/Gamification Parity & Async FinOps

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #9
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

Live homelab auditing after Loop #8 surfaced three high-impact operational and data-quality gaps:

1. **No automated rollback gate on deploy:** Deploying new local images to `~/homelab/biometric-coach` lacked automatic image snapshotting, smoke-test gating, and auto-rollback on regression.
2. **Blocking FinOps BigQuery inserts:** `log_llm_call()` ran synchronous `client.insert_rows_json()` inline during `/chat` turns, adding avoidable tail latency.
3. **GCP data parity gaps:** `GCPStorageEngine.get_daily_physiology()` did not join `sleep_history`, leaving `sleep_score` blank on the live Android PWA; `gamification_state` used no-op default hooks on GCP; and Firestore `.where(field, op, val)` emitted positional-argument deprecation warnings.

## Decision

1. **Rollback Guardrails (`docs/ai-loop/ROLLBACK.md` + `scripts/deploy_homelab_safe.sh`):**
   - Snapshot existing `biometric-api:local-ai-loop` as `biometric-api:rollback-prev` before every rebuild/deploy, and tag each deploy with `biometric-api:${LOOP_TAG}`.
   - Gate every deploy on automated HTTP 200 smoke checks inside the container; auto-restore `rollback-prev` on any failure.
2. **Non-Blocking FinOps (`api/src/utils/finops.py`):**
   - Dispatch BigQuery `insert_rows_json()` on a daemon thread (`_insert_finops_row`) so LLM responses return immediately while preserving observability.
3. **GCP Storage Parity (`api/src/storage/gcp_engine.py`):**
   - `LEFT JOIN` deduplicated `hrv_history` and `sleep_history` (verified against live schemas: `quality`, `duration_sec`, `deep_sec`, `rem_sec`, `restless_moments`, `status`, `baseline_low`, `baseline_high`) in `get_daily_physiology()`.
   - Persist `gamification_state/{user_id}` in Firestore (`get_gamification_state` / `save_gamification_state`).
   - Migrate all positional `.where(...)` calls to `FieldFilter(...)` (zero deprecation warnings).

## Consequences

### Positive
- Safe, repeatable homelab deployments with automatic rollback in seconds.
- Zero blocking BigQuery insert overhead on `/chat` / `/chat/stream`.
- Live Android PWA displays real Garmin sleep scores, sleep architecture, and HRV status on GCP mode.
- Gamification streaks, unlock timestamps, and daily missions persist durably across container restarts in Firestore.

### Negative
- Daemon-thread FinOps inserts are best-effort if the process terminates abruptly mid-request.

### Mitigations
- Structured FinOps log lines (`💰 FinOps [...]`) are still emitted synchronously before the background insert runs.

## Verification

- `api/tests/test_gcp_parity_and_finops.py` covering deduplicated sleep join SQL, Firestore `gamification_state` round-trip, `FieldFilter` usage, and async non-blocking `log_llm_call`.
- Full check suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`).

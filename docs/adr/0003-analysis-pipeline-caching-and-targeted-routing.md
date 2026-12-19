# 0003: Analysis Pipeline Caching, Persistent DuckDB & Targeted Routing

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #3
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

Loop #2 baseline measurements and code inspection revealed four concrete latency bottlenecks:

1. **Per-query DuckDB open/close & Pandas conversion overhead:** `LocalStorageEngine` opened and closed a DuckDB file connection on every read and materialized rows via `.df().to_dict(orient="records")` (3 reads averaged **62.65 ms, p95 69.06 ms**).
2. **Uncached local context retrieval:** `_retrieve_biometric_data_local()` bypassed the caching layer used by the GCP path (averaged **45.91 ms, p95 66.97 ms** even on identical repeated calls).
3. **Unconditional 3-specialist LLM fan-out:** `route_from_retriever()` dispatched every biometric query (`sleep`, `hrv`, `nutrition`, `activities`) to all 3 specialist agents (`injury_prevention`, `sleep_recovery`, `metabolic_nutrition`), tripling LLM calls and token cost on single-domain queries.
4. **Redundant router & memory-extractor LLM calls:** Simple greetings (`hi`, `hola`, `thanks`) and slash commands invoked the router LLM unnecessarily, and `node_memory_extractor` ran on `none`/`sync` intents.

## Decision

Apply focused, low-complexity optimizations with zero new dependencies:

1. **Persistent Thread-Safe DuckDB Connection & Direct Cursor Mapping (`api/src/storage/local_engine.py`, `factory.py`):**
   - Reuse one persistent `duckdb.DuckDBPyConnection` guarded by `threading.RLock`, with explicit `close()` called on `atexit` and `reset_storage_engine()`.
   - Replace `.df().to_dict(orient="records")` on hot reads with `_query_dicts()` (`[dict(zip(cols, row)) for row in cursor.fetchall()]`), avoiding Pandas DataFrame allocation.
2. **Local Retriever TTL Cache with Write Invalidation (`api/src/tools/retriever.py`, `local_engine.py`, `web_ui.py`):**
   - Add a thread-safe TTL cache (`RETRIEVER_CACHE_TTL_SECONDS`, default `60s`) for local-mode `retrieve_biometric_data()` calls, bypassed when `force_reload=True` and returning shallow copies to prevent accidental caller mutation.
   - Automatically invalidate on storage writes (`insert_activities`, `insert_daily_physiology`, `log_health_status`, `update_user_profile`, `save_user_goal`, `delete_user_data`) and `invalidate_dashboard_cache()`.
3. **Targeted Specialist Fan-Out & Fast Pre-Router (`api/src/agent/graph.py`):**
   - `sleep`/`hrv` → `["sleep_recovery"]` (1 specialist instead of 3).
   - `nutrition` → `["metabolic_nutrition"]` (1 specialist instead of 3).
   - `activities` → `["injury_prevention"]` (1 specialist instead of 3).
   - `full` (and default) → all 3 specialists.
   - Deterministic pre-router bypasses router LLM for unmistakable greetings/acks and `/sync`.
   - `node_memory_extractor` fast-skips LLM calls when `intent` is `none` or `sync`.

## Consequences

### Positive
- Eliminates per-query DuckDB open/close and Pandas conversion overhead on the hot read path.
- Cuts warm repeated local retrieval latency from tens of milliseconds to sub-millisecond cache hits.
- Reduces LLM calls by 67% on single-domain queries (1 specialist vs. 3) and skips router/memory LLM calls on greetings and syncs.

### Negative
- In-memory TTL cache is per-process and requires consistent invalidation on writes.

### Mitigations
- Every mutating method in `LocalStorageEngine` and `invalidate_dashboard_cache()` clears affected user cache entries automatically.
- `force_reload=True` guarantees callers can always read fresh storage state.

## Verification

- Before/after latency benchmark comparing `retrieve_local_ms` (cold & warm) and `duckdb_3queries_ms` recorded in `docs/ai-loop/BITACORA.md`.
- Updated `api/tests/test_graph_routing.py` and new `api/tests/test_pipeline_performance.py`.
- Full verification suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`, `pre-commit`).

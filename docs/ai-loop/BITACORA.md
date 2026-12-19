# AI Improvement Log (Bitácora)

Every completed loop is recorded below using the mandatory format:

- **Loop #N – [Improvement Name]**
- **Hypothesis:** What problem it targets and the expected improvement.
- **Diff Summary:** Key files touched and what concretely changed.
- **ADRs / Docs Updated:** Links to any ADRs or docs created/updated.
- **Evidence / Metrics (Before vs. After):** Execution times, security checks passed, lines removed, simplified endpoints, or UI description.
- **Score (@Evaluator):** 1–10 rating across *Impact*, *Simplicity*, *Security/Hardening*, and *Fun/UX*.
- **Verdict:** `KEEP`, `ITERATE`, or `REVERT`.

---

## Loop #0 – Agent Infrastructure & Resilience Setup (Phase 0)

- **Hypothesis:** Establishing explicit `@Architect` / `@Builder` / `@Evaluator` roles, an ADR Gate, persistent state (`STATE.md`), and a structured improvement log (`BITACORA.md`) makes iterative refactoring resilient to quota resets and prevents scope creep.
- **Diff Summary:**
  - Updated [.agents.md](../../.agents.md) with the Continuous Improvement Loop Protocol while preserving all existing engineering and coaching rules.
  - Added [docs/adr/0000-adr-template.md](../adr/0000-adr-template.md) and [docs/adr/README.md](../adr/README.md).
  - Added [docs/ai-loop/STATE.md](STATE.md) and [docs/ai-loop/BITACORA.md](BITACORA.md).
- **ADRs / Docs Updated:**
  - `.agents.md`
  - `docs/adr/0000-adr-template.md`
  - `docs/adr/README.md`
  - `docs/ai-loop/STATE.md`
  - `docs/ai-loop/BITACORA.md`
- **Evidence / Metrics (Before vs. After):**
  - Before: No persistent loop state, no ADR directory/template, no structured improvement log.
  - After: Dedicated branch `feat/ai-improvement-loop` created; 5 governance/resilience files in place; pre-commit hooks verified on all Phase 0 files.
- **Score (@Evaluator):** Impact: 8/10 | Simplicity: 10/10 | Security/Hardening: 7/10 | Fun/UX: 6/10
- **Verdict:** `KEEP`

---

## Loop #1 – Repository & System Hardening Baseline

- **Hypothesis:** Eliminating hardcoded OAuth client IDs, plaintext LLM API key persistence, unsanitized vault paths, non-constant-time key checks, missing HTTP security headers/CORS/rate limiting, and floating CI/container configs establishes a safe, reproducible baseline with zero new dependencies.
- **Diff Summary:**
  - Added [api/src/security/middleware.py](../../api/src/security/middleware.py) (stdlib-only `get_allowed_cors_origins`, `SecurityHeadersMiddleware` with conditional HSTS, thread-safe sliding-window `RateLimitMiddleware` exempting `/health`).
  - Hardened [api/main.py](../../api/main.py) (rotating log handler with read-only fallback, CORS + headers + rate-limit middleware ordering, Pydantic bounds on `/chat`, `/sync`, `/v1/chat/completions`, `except HTTPException: raise`, loopback default `API_HOST=127.0.0.1` and `API_RELOAD=false`).
  - Hardened [api/src/security/auth.py](../../api/src/security/auth.py) (`hmac.compare_digest` for master API key, `X-User-ID` regex validation supporting email-style IDs).
  - Hardened [api/src/utils/vault.py](../../api/src/utils/vault.py) (`_sanitize_identifier` + `_safe_token_path` containment check rejecting traversal/separators across all vault methods, `0o700` on `vault_dir`).
  - Removed hardcoded Google (`188311881874-...`) and Fitbit (`23BXYZ`) default OAuth client IDs from [api/src/routers/web_ui.py](../../api/src/routers/web_ui.py) and [api/templates/setup.html](../../api/templates/setup.html) (value removed; placeholder remains).
  - Stopped writing LLM API keys in plaintext to `system_config.json`; persisted encrypted in `LocalSecureVault` (`provider="llm_api_key"`, `user_id="system"`), set `0o600` on `system_config.json`, and loaded encrypted key in [api/src/utils/config.py](../../api/src/utils/config.py).
  - Hardened [api/Dockerfile](../../api/Dockerfile) (removed `/root/.garminconnect`, `/health` healthcheck, OCI labels), [api/.dockerignore](../../api/.dockerignore), and [docker-compose.example.yml](../../docker-compose.example.yml) (`127.0.0.1:8000:8000`, `:ro` env mount, `no-new-privileges`, `cap_drop: [ALL]`, `read_only: true`, `tmpfs`).
  - Hardened [.gitignore](../../.gitignore), removed stray `test-message`, added [api/.env.example](../../api/.env.example), updated [.pre-commit-config.yaml](../../.pre-commit-config.yaml) (`detect-private-key`, `uv-lock-check`), [Makefile](../../Makefile) (`uv lock --check` in `security`), [.github/workflows/ci.yml](../../.github/workflows/ci.yml) (`--frozen`, `uv lock --check`, pinned `aquasecurity/trivy-action@0.30.0`), and [.github/workflows/release.yml](../../.github/workflows/release.yml) (least-privilege per-job permissions, `--frozen`, `uv lock --check`).
  - Added [api/tests/test_security_hardening.py](../../api/tests/test_security_hardening.py) (15 new security test cases).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0001-repository-and-runtime-security-hardening.md](../adr/0001-repository-and-runtime-security-hardening.md) and indexed in [docs/adr/README.md](../adr/README.md).
  - Updated [README.md](../../README.md) and [docs/README.md](../README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: 175 passed, 3 skipped; hardcoded OAuth IDs in 4 code/template locations; plaintext LLM API keys written to `system_config.json`; 0 HTTP security headers, no CORS allow-list, no rate limiter; floating `trivy-action@master`; `S104` in `main.py`; stray `test-message`.
  - After: **190 passed, 3 skipped (49.71% total coverage, threshold 47%)**; `uv lock --check` (215 packages), `ruff check`, `ruff format --check`, `mypy` (114 files), `ruff check --select S --extend-ignore S608,S104`, and `pre-commit run --all-files` (including `gitleaks`, `detect-private-key`, `uv-lock-check`) all **PASSED (exit 0)**; 0 hardcoded OAuth default values; 0 new dependencies; `pip-audit` returned HTTP 403 from PyPI in the offline sandbox environment (must be re-run in CI or networked shell).
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 6/10
- **Verdict:** `KEEP`

---

## Loop #2 – Performance Audit & Simplification to Single-Athlete Mode

- **Hypothesis:** Replacing multi-tenant onboarding ceremony with a declarative single-athlete config (`athlete.json` + `GET/PUT /api/v1/athlete`) eliminates onboarding friction while establishing reproducible latency baselines for Loop #3 optimization.
- **Diff Summary:**
  - Added [api/src/utils/athlete.py](../../api/src/utils/athlete.py) (`AthleteZones` with monotonic validation, `AthleteConfig`, `is_single_athlete_mode`, atomic `0o600` `save_athlete_config`, `load_athlete_config` with env overrides, `get_active_athlete_id`, `sync_athlete_config_to_storage`).
  - Added declarative template [api/athlete.example.json](../../api/athlete.example.json).
  - Wired single-athlete defaults into [api/main.py](../../api/main.py), [api/src/security/auth.py](../../api/src/security/auth.py), and [api/src/routers/web_ui.py](../../api/src/routers/web_ui.py) (`GET/PUT /api/v1/athlete`, encrypted `watch_tokens_json` import).
  - Updated [api/.env.example](../../api/.env.example) and [README.md](../../README.md).
  - Added [api/tests/test_single_athlete.py](../../api/tests/test_single_athlete.py) (4 new test cases).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0002-single-athlete-mode-and-declarative-config.md](../adr/0002-single-athlete-mode-and-declarative-config.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: Multi-user ceremony across onboarding/headers/scheduler; no declarative athlete config; baseline `retrieve_local_ms: mean=45.91ms p95=66.97ms`, `duckdb_3queries_ms: mean=62.65ms p95=69.06ms`.
  - After: Single declarative file + 1-call `PUT /api/v1/athlete` onboarding (legacy endpoints preserved); **194 passed, 3 skipped**; `uv lock --check`, `ruff`, `mypy` (116 files), `S` SAST all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 7/10
- **Verdict:** `KEEP`

---

## Loop #3 – Analysis Pipeline Optimization (Persistent DuckDB, Caching & Targeted Routing)

- **Hypothesis:** Replacing per-query DuckDB open/close + Pandas conversion with a persistent thread-safe connection, adding TTL caching with write invalidation to local retrieval, and routing single-domain intents to only their relevant specialist cuts both local I/O latency and LLM token/call volume sharply.
- **Diff Summary:**
  - Updated [api/src/storage/local_engine.py](../../api/src/storage/local_engine.py) (persistent `threading.RLock`-guarded DuckDB connection, `close()` + `atexit`, `_query_dicts()` direct cursor mapping without Pandas, automatic cache invalidation on writes).
  - Updated [api/src/storage/factory.py](../../api/src/storage/factory.py) to close storage engines on `reset_storage_engine()`.
  - Updated [api/src/tools/retriever.py](../../api/src/tools/retriever.py) (thread-safe local TTL cache with `RETRIEVER_CACHE_TTL_SECONDS`, `force_reload` bypass, `invalidate_retriever_cache()`).
  - Updated [api/src/routers/web_ui.py](../../api/src/routers/web_ui.py) so `invalidate_dashboard_cache()` also clears retriever cache.
  - Updated [api/src/agent/graph.py](../../api/src/agent/graph.py) (targeted specialist fan-out: 1 specialist for `sleep`/`hrv`/`nutrition`/`activities` vs. 3 for `full`; deterministic greeting/`/sync` pre-router; memory-extractor fast-skip on `none`/`sync`).
  - Updated [api/tests/test_graph_routing.py](../../api/tests/test_graph_routing.py) and added [api/tests/test_pipeline_performance.py](../../api/tests/test_pipeline_performance.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0003-analysis-pipeline-caching-and-targeted-routing.md](../adr/0003-analysis-pipeline-caching-and-targeted-routing.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - `duckdb_3queries_ms`: **62.65 ms (p95 69.06 ms) → 6.15 ms (p95 6.98 ms)** (**10.2× faster**).
  - `retrieve_local_ms` (cold): **45.91 ms (p95 66.97 ms) → 11.46 ms (p95 49.20 ms)** (**4.0× faster**).
  - `retrieve_local_ms` (warm cached): **45.91 ms → 0.316 ms (p95 1.18 ms)** (**145× faster**).
  - Single-domain LLM specialist calls: **3 → 1 (67% reduction)**; greetings skip both router and memory-extractor LLM calls.
  - Tests: **203 passed, 3 skipped**; `uv lock --check`, `ruff`, `mypy` (117 files), `S` SAST all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 8/10
- **Verdict:** `KEEP`

---

## Loop #4 – Backend Gamification Engine (XP, Streaks, Badges & Quests)

- **Hypothesis:** Turning real biometric habits (Zone 2 aerobic runs, sleep ≥ 80, HRV resilience, ACWR sweet-spot, daily check-ins) into RPG progression, Duolingo-style streaks with smart recovery Freeze Shields, badges, and weekly quests makes using the platform engaging without fabricating metrics.
- **Diff Summary:**
  - Added [api/src/gamification/engine.py](../../api/src/gamification/engine.py) and [api/src/gamification/__init__.py](../../api/src/gamification/__init__.py) (pure-domain XP/level curve, 6 RPG ranks, Freeze-Shield streaks, 11 biometric badges, 3 rolling weekly quests).
  - Added `gamification_state` SQLite table and default hooks in [api/src/storage/base.py](../../api/src/storage/base.py) and [api/src/storage/local_engine.py](../../api/src/storage/local_engine.py) (including cascade deletion in `delete_user_data`).
  - Added [api/src/routers/gamification.py](../../api/src/routers/gamification.py) (`/api/v1/gamification/{summary,badges,quests,checkin}` with strict Pydantic bounds) and registered in [api/main.py](../../api/main.py).
  - Embedded `"gamification"` payload in `/dashboard/data` ([api/src/routers/web_ui.py](../../api/src/routers/web_ui.py)).
  - Added [api/tests/test_gamification.py](../../api/tests/test_gamification.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0004-biometric-gamification-engine.md](../adr/0004-biometric-gamification-engine.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: Purely diagnostic telemetry; 0 gamification mechanics, 0 badges, 0 quests, 0 streaks.
  - After: 11 real biometric badges, 3 weekly quests, 6 RPG ranks, smart recovery Freeze Shields, 4 validated REST endpoints; **206 passed, 3 skipped**; `uv lock --check`, `ruff`, `mypy` (121 files), `S` SAST all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 9/10
- **Verdict:** `KEEP`

---

## Loop #5 – MCP Server Consolidation & Hardening

- **Hypothesis:** Protecting `/mcp` with pure-ASGI API-key authentication (preserving SSE streaming), enforcing strict input validation with single-athlete defaults on every MCP tool, and exposing gamification/check-in/profile tools completes the MCP-First agent interface safely.
- **Diff Summary:**
  - Added pure-ASGI `MCPAuthMiddleware` to [api/src/security/middleware.py](../../api/src/security/middleware.py) (constant-time `hmac.compare_digest` master key check + `StorageEngine.validate_api_key`, returns JSON `401`/`403` without breaking SSE).
  - Wrapped `/mcp` mount with `MCPAuthMiddleware` in [api/main.py](../../api/main.py).
  - Hardened all 14 existing tools and added 4 new tools in [api/src/mcp_server.py](../../api/src/mcp_server.py) (`mcp_get_gamification_status`, `mcp_get_weekly_quests`, `mcp_daily_checkin`, `mcp_get_athlete_profile`) with strict validators and structured JSON error payloads (18 tools total).
  - Updated [README.md](../../README.md) and added [api/tests/test_mcp_server.py](../../api/tests/test_mcp_server.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0005-mcp-first-consolidation-and-hardening.md](../adr/0005-mcp-first-consolidation-and-hardening.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: Unauthenticated `/mcp` mount; 14 MCP tools with unvalidated inputs and no gamification exposure.
  - After: Pure-ASGI authenticated `/mcp` mount; 18 strictly validated tools defaulting to active single athlete; **209 passed, 3 skipped**; `uv lock --check`, `ruff`, `mypy` (122 files), `S` SAST all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 9/10 | Security/Hardening: 10/10 | Fun/UX: 8/10
- **Verdict:** `KEEP`

---

## Loop #6 – Mobile-First Tactical RPG Android PWA

- **Hypothesis:** Replacing the 1,888-line CDN-heavy desktop dashboard with a zero-CDN, offline-capable, Android-installable Tactical RPG PWA eliminates external supply-chain dependencies, enables a strict CSP, and puts streaks, XP, quests, and badges front and center.
- **Diff Summary:**
  - Added [api/static/pwa/icon.svg](../../api/static/pwa/icon.svg), valid stdlib-generated PNGs (`icon-192.png`, `icon-512.png`), [manifest.webmanifest](../../api/static/pwa/manifest.webmanifest), [sw.js](../../api/static/pwa/sw.js), [app.css](../../api/static/pwa/app.css) (zero-CDN obsidian `#090B0E` + electric volt `#C8FF00` tactical HUD), and [app.js](../../api/static/pwa/app.js) (4-tab HUD/Quests/Badges/Log + SVG sparklines + 1-tap check-in + `beforeinstallprompt`).
  - Rewrote [api/templates/dashboard.html](../../api/templates/dashboard.html) (1,888 lines → **178 lines**, **90.6% reduction**, 0 external CDNs).
  - Mounted `/static`, `/`, `/manifest.webmanifest`, and `/sw.js` in [api/main.py](../../api/main.py) and copied `static` in [api/Dockerfile](../../api/Dockerfile).
  - Added strict `Content-Security-Policy` (non-Swagger routes) in [api/src/security/middleware.py](../../api/src/security/middleware.py).
  - Updated [api/tests/test_api_endpoints.py](../../api/tests/test_api_endpoints.py) and added [api/tests/test_pwa.py](../../api/tests/test_pwa.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0006-mobile-first-android-pwa-architecture.md](../adr/0006-mobile-first-android-pwa-architecture.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - `dashboard.html`: **1,888 lines + 3 external CDNs → 178 lines + 0 external CDNs** (modular PWA assets totaling 811 lines).
  - Installability: Valid WebAPK manifest (`standalone`), `Service-Worker-Allowed: /`, valid `192x192` & `512x512` PNG magic bytes, strict `default-src 'self'` CSP.
  - Tests: **213 passed, 3 skipped (53.57% coverage, threshold 47%)**; `uv lock --check`, `ruff`, `mypy` (123 files), `S` SAST all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 10/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #7 – Final Hardening Polish, `ARCHITECTURE.md`, Zero-CDN Setup & E2E Verification

- **Hypothesis:** Aligning root `ARCHITECTURE.md`, eliminating the last CDN dependency (`setup.html`), syncing `README.md`/`docs/README.md` with all 6 ADRs, and verifying the complete integrated loop end-to-end ensures documentation accuracy, visual cohesion, and regression-free delivery.
- **Diff Summary:**
  - Created [ARCHITECTURE.md](../../ARCHITECTURE.md) with Mermaid topology diagram, security/data/MCP/PWA layers, and ADR index (`0001`–`0006`).
  - Refactored [api/templates/setup.html](../../api/templates/setup.html) (859 lines + Tailwind CDN → streamlined zero-CDN tactical Single-Athlete & System Setup page reusing `/static/pwa/app.css`).
  - Synced [README.md](../../README.md) and [docs/README.md](../README.md) to reference `ARCHITECTURE.md` and all 6 ADRs (`0001`–`0006`).
  - Added [api/tests/test_e2e_platform_loop.py](../../api/tests/test_e2e_platform_loop.py) verifying single-athlete onboarding → local cache + invalidation → gamification check-in → coherent MCP tools → zero-CDN CSP-protected PWA/setup pages.
- **ADRs / Docs Updated:**
  - Created `ARCHITECTURE.md`; updated `README.md`, `docs/README.md`, `docs/ai-loop/STATE.md`, and `docs/ai-loop/BITACORA.md`.
- **Evidence / Metrics (Before vs. After):**
  - `setup.html`: **859 lines + Tailwind CDN → zero external CDNs** across all templates (`api/templates/` clean of `https://cdn.`).
  - Tests: **214 passed, 3 skipped (53.60% coverage, threshold 47%)**; `test_api_endpoints.py` + `test_e2e_platform_loop.py`: **25 passed** after restoring raw `&` label match.
  - `uv lock --check`, `ruff check`, `ruff format --check`, `mypy` (124 files), `S` SAST, and `pre-commit run --all-files` (`gitleaks`, `detect-private-key`, `uv-lock-check`) all **PASSED (exit 0)**.
  - Note: `pip-audit` remains blocked offline (`403` to `pypi.org` in sandbox) and should be confirmed in CI.
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 10/10 | Security/Hardening: 10/10 | Fun/UX: 9/10
- **Verdict:** `KEEP`

---

## Loop #8 – Live Homelab Performance, Coach Markdown UX & Garmin Sync Hotfix

- **Hypothesis:** Live homelab testing showed `/chat` taking ~36s (`FULL` status report triggered router LLM + 3-specialist fan-out totaling ~57k prompt tokens + memory extractor), raw Markdown rendered as plain text in `.coach-reply`, redundant parallel BigQuery fetch between `/dashboard/data` and `/api/v1/gamification/summary`, and Garmin sync failing with `PermissionError` on legacy `root:root` token JSONs in `~/.garminconnect`. Fixing all four delivers a snappy, readable, reliable mobile experience.
- **Diff Summary:**
  - Updated [api/src/agent/graph.py](../../api/src/agent/graph.py) (`FAST_COACH_MODE`, `_compact_context_json`, fast status pre-router, single-pass short-circuit to `analyzer`, `tools=[]` for pure read-only status queries, short-query memory-extractor fast-skip).
  - Updated [api/src/agent/prompts.py](../../api/src/agent/prompts.py) (concise ≤ 180-word mobile-first tactical output: Verdict, compact 4–6 row table, ≤ 3 bullets, 1 Next Step).
  - Updated [api/static/pwa/app.js](../../api/static/pwa/app.js), [api/static/pwa/app.css](../../api/static/pwa/app.css), and [api/static/pwa/sw.js](../../api/static/pwa/sw.js) (zero-CDN XSS-safe `renderMarkdown()` with styled tables/headings/lists/code, live elapsed timer, single-fetch `/dashboard/data`, SW cache bumped to `biorpg-shell-v2`).
  - Updated [api/src/routers/web_ui.py](../../api/src/routers/web_ui.py) so `dashboard_data()` computes gamification directly from already-fetched records (eliminating duplicate BigQuery/Firestore queries).
  - Updated [api/src/utils/provider_factory.py](../../api/src/utils/provider_factory.py) (`_write_temp_garmin_tokens()` fallback to tempdir on `PermissionError`/`OSError`).
  - Added `FAST_COACH_MODE=true` to [api/.env.example](../../api/.env.example) and new tests in [api/tests/test_pipeline_performance.py](../../api/tests/test_pipeline_performance.py) and [api/tests/test_pwa.py](../../api/tests/test_pwa.py).
- **ADRs / Docs Updated:**
  - Updated `docs/ai-loop/BITACORA.md`, `docs/ai-loop/STATE.md`, and `api/.env.example`.
- **Evidence / Metrics (Before vs. After):**
  - Before (live homelab): `POST /chat` ("provide a status report.") = **36.0s** (router 2s + retrieval 3.3s + 3 specialists 21.8s + analyzer 7.5s + memory 0.9s); raw Markdown text wall; double BigQuery fetch on `/dashboard`; Garmin sync `PermissionError`.
  - After: **217 passed, 3 skipped**; `uv lock --check`, `ruff`, `mypy` (124 files), `S` SAST all **PASSED (exit 0)**; single-pass coach mode, zero-CDN Markdown rendering, single-fetch dashboard, tempdir fallback for legacy root tokens. *(Live post-deploy latency verified in homelab right after this commit.)*
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #9 – Rollback Guardrails, GCP Sleep/Gamification Parity & Async FinOps

- **Hypothesis:** Adding automated image snapshotting + smoke-test rollback gates protects every homelab deploy; moving FinOps BigQuery inserts to a daemon thread eliminates synchronous tail latency; joining deduplicated `sleep_history` into `GCPStorageEngine.get_daily_physiology()` and persisting `gamification_state` in Firestore gives live GCP users complete sleep & RPG persistence; and migrating `.where(...)` to `FieldFilter(...)` removes deprecation warnings.
- **Diff Summary:**
  - Created [docs/ai-loop/ROLLBACK.md](ROLLBACK.md) and [scripts/deploy_homelab_safe.sh](../../scripts/deploy_homelab_safe.sh) (`rollback-prev` snapshot, `loop-NN` tags, HTTP 200 smoke checks, auto-rollback).
  - Updated [api/src/utils/finops.py](../../api/src/utils/finops.py) to dispatch BigQuery `insert_rows_json` asynchronously on a daemon thread.
  - Updated [api/src/storage/gcp_engine.py](../../api/src/storage/gcp_engine.py) (`FieldFilter` migration, deduplicated `hrv_history` + `sleep_history` joins, Firestore `gamification_state` persistence).
  - Added [api/tests/test_gcp_parity_and_finops.py](../../api/tests/test_gcp_parity_and_finops.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0007-rollback-guardrails-gcp-parity-and-async-finops.md](../adr/0007-rollback-guardrails-gcp-parity-and-async-finops.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: Manual unguarded deploys; synchronous BigQuery FinOps inserts; blank `sleep_score` in GCP PWA; no Firestore `gamification_state`; 3 Firestore deprecation warnings per test run.
  - After: Automated rollback script with smoke gate; non-blocking FinOps (< 80ms verified under 150ms simulated BQ latency); deduplicated sleep/HRV SQL join; **28/28 targeted tests passed, 0 Firestore warnings**, `mypy` (125 files) & `S` SAST clean.
- **Score (@Evaluator):** Impact: 9/10 | Simplicity: 9/10 | Security/Hardening: 10/10 | Fun/UX: 9/10
- **Verdict:** `KEEP`

---

## Loop #10 – True SSE Streaming Coach (`/chat/stream`) & Quick Prompt Chips

- **Hypothesis:** Streaming LLM tokens over SSE with `X-Accel-Buffering: no` (bypassing Nginx Proxy Manager buffering) plus 1-tap quick prompt chips drastically reduces perceived wait time and removes mobile typing friction.
- **Diff Summary:**
  - Added `POST /chat/stream` to [api/main.py](../../api/main.py) (rate-limited via `_LLM_PATHS` in [api/src/security/middleware.py](../../api/src/security/middleware.py)) with fast-stream `llm.astream` for read-only status queries and graph-stream fallback for tool/planning turns.
  - Added 4 quick prompt chips + session thread history (`CLEAR`) in [api/templates/dashboard.html](../../api/templates/dashboard.html), [api/static/pwa/app.css](../../api/static/pwa/app.css), and live SSE Markdown renderer in [api/static/pwa/app.js](../../api/static/pwa/app.js) showing `TTFT` and `TOTAL` latency (with automatic fallback to `POST /chat`).
  - Added [api/tests/test_chat_streaming.py](../../api/tests/test_chat_streaming.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0008-sse-streaming-coach-and-quick-prompts.md](../adr/0008-sse-streaming-coach-and-quick-prompts.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: Blocking `POST /chat` waits silently until full completion; manual typing on mobile.
  - After: Live SSE token streaming (`meta` → `token` → `done`, `X-Accel-Buffering: no`), progressive Markdown rendering, 4 1-tap quick prompt chips, 5-turn thread; **23/23 targeted tests passed**, `mypy` (126 files) & `S` SAST clean.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #11 – Tactical Readiness Score, RPG Attributes, Boss Mission & Daily Micro-Missions

- **Hypothesis:** Adding an instant 0 ms Readiness Score (with Body Battery false-green guard), 5 real-data RPG attributes, a Boss Mission countdown tied to the athlete's active goal, claimable Daily Micro-Missions, and synced-day streak continuity makes the daily game loop genuinely fun, honest, and actionable before any LLM call runs.
- **Diff Summary:**
  - Extended [api/src/gamification/engine.py](../../api/src/gamification/engine.py) & [api/src/gamification/__init__.py](../../api/src/gamification/__init__.py) with `ReadinessAssessment`, `AthleteAttributes`, `BossMission`, `DailyMission`, `claim_daily_mission()`, and synced-day streak fix.
  - Added `POST /api/v1/gamification/missions/{mission_id}/claim` in [api/src/routers/gamification.py](../../api/src/routers/gamification.py) and passed `goals=goals` in [api/src/routers/web_ui.py](../../api/src/routers/web_ui.py).
  - Added `mcp_get_readiness_brief` and `mcp_claim_daily_mission` to [api/src/mcp_server.py](../../api/src/mcp_server.py) (**20 MCP tools total**).
  - Updated [api/tests/test_gamification.py](../../api/tests/test_gamification.py) and [api/tests/test_mcp_server.py](../../api/tests/test_mcp_server.py).
- **ADRs / Docs Updated:**
  - Created [docs/adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md](../adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md) and indexed in [docs/adr/README.md](../adr/README.md).
- **Evidence / Metrics (Before vs. After):**
  - Before: No 0 ms readiness score, no RPG attributes, no goal Boss Mission, no interactive daily missions, streak stuck at `1d` between workouts despite daily syncs.
  - After: Deterministic 0–100 Readiness + False-Green Guard, 5 attributes (`AER/PWR/REC/SLP/DSC`), Boss Mission countdown, idempotent claimable Daily Missions (+20/+35 XP), 20 MCP tools; **8/8 targeted tests passed**, `mypy` (126 files) & `S` SAST clean.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 9/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #12 – Tactical RPG HUD Polish (Readiness Hero, Boss Mission, SVG Radar & Tactile Feedback)

- **Hypothesis:** Surfacing the 0 ms Readiness Hero (with false-green Body Battery badge), Boss Mission countdown, interactive claimable Daily Micro-Missions, 5-axis SVG Character Radar, `MIN/AVG/LAST` sparklines, tap-to-inspect activities, and optional Web Audio SFX/haptics transforms the Android PWA from a telemetry viewer into a genuinely fun, responsive tactical sports RPG.
- **Diff Summary:**
  - Updated [api/templates/dashboard.html](../../api/templates/dashboard.html) with `#readiness-card`, `#boss-card`, `#daily-missions`, `#attr-radar` + `#attr-bars`, sparkline `MIN/AVG/LAST` meta spans, `#btn-sfx`, `#xp-pop`, `#levelup-banner`, tap-to-inspect activities, and updated `20 tools` label.
  - Updated [api/static/pwa/app.css](../../api/static/pwa/app.css) with tactical HUD styles for Readiness Hero, status pills, Boss Mission, Daily Missions, Radar, Activity Inspector, floating XP pop, level-up banner, and active SFX button.
  - Updated [api/static/pwa/app.js](../../api/static/pwa/app.js) with zero-CDN Web Audio synth `playChime()`, `rewardJuice()` haptics/XP pop/level-up banner, `renderRadar()` 5-axis SVG + bars, interactive `claimMission()`, `ASK WHY →` prompt shortcut, latest non-null `sleep_score` fallback, `MIN/AVG/LAST` sparkline stats, tap-to-expand activity inspector, and `localStorage`-persisted SFX toggle.
  - Bumped Service Worker cache in [api/static/pwa/sw.js](../../api/static/pwa/sw.js) to `biorpg-shell-v3` / `biorpg-data-v3`.
  - Updated [api/tests/test_pwa.py](../../api/tests/test_pwa.py) for all v3 HUD elements and SSE/radar hooks.
  - Cleaned up duplicate Loop #11 entry in `docs/ai-loop/BITACORA.md`.
- **ADRs / Docs Updated:**
  - Builds directly on [docs/adr/0006-mobile-first-android-pwa-architecture.md](../adr/0006-mobile-first-android-pwa-architecture.md), [docs/adr/0008-sse-streaming-coach-and-quick-prompts.md](../adr/0008-sse-streaming-coach-and-quick-prompts.md), and [docs/adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md](../adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md).
  - Updated `docs/ai-loop/BITACORA.md` and `docs/ai-loop/STATE.md`.
- **Evidence / Metrics (Before vs. After):**
  - Before: Static telemetry tiles with no readiness hero, no boss mission, no interactive missions, no radar sheet, no audio/haptic reward loop; Service Worker `biorpg-shell-v2`; coverage 53.60%.
  - After: Full tactical RPG game loop (zero CDNs, strict CSP intact, SW `biorpg-shell-v3`); **224 passed, 3 skipped (55.67% total coverage, threshold 47%)**; `uv lock --check` (215 packages), `ruff check`, `ruff format --check` (127 files), `mypy` (126 files), `S` SAST, and `pre-commit run --all-files` (including `gitleaks`, `detect-private-key`, `uv-lock-check`) all **PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 9/10 | Security/Hardening: 10/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #13 – Doc Sync, Rollback-Guarded Homelab Deploy & Live Production Benchmarks

- **Hypothesis:** Aligning `ARCHITECTURE.md`, `README.md`, and `docs/README.md` with ADRs `0001`–`0009` and deploying Loops #9–#12 via `scripts/deploy_homelab_safe.sh` validates real GCP sleep/HRV/Firestore parity, live SSE token streaming, zero deprecation warnings, and automated rollback readiness on production homelab data.
- **Diff Summary:**
  - Updated [ARCHITECTURE.md](../../ARCHITECTURE.md) (Mermaid topology with 20 MCP tools, `/chat/stream`, `biorpg-shell-v3`, GCP parity, Layer 7 Operations/Rollback, ADR rows `0007`–`0009`).
  - Updated [README.md](../../README.md) and [docs/README.md](../README.md) to reflect ADRs `0001`–`0009`, 20 MCP tools, SSE streaming, Tactical Readiness/Boss/Daily Missions, and [ROLLBACK.md](ROLLBACK.md).
  - Deployed `biometric-api:local-ai-loop` (`biometric-api:loop-13`, `1001:1001`) via `scripts/deploy_homelab_safe.sh`, snapshotting prior image as `biometric-api:rollback-prev`.
- **ADRs / Docs Updated:**
  - `ARCHITECTURE.md`, `README.md`, `docs/README.md`, `docs/ai-loop/BITACORA.md`, `docs/ai-loop/STATE.md`.
- **Evidence / Metrics (Before vs. After):**
  - `POST /chat` / `POST /chat/stream` (`"provide a status report."`, live homelab): **36.0s** (baseline) → **13.82s** (Loop #8) → **6.06s total / 4.68s TTFT** (warm retrieval `1.5 ms`, `meta` in `6.1 ms`, `205` words, `X-Accel-Buffering: no`, strict CSP; **5.9× faster vs. baseline**, **2.3× faster vs. Loop #8**). First cold stream after restart took **7.38s** (including `2.60s` live BigQuery/Firestore retrieval).
  - `/dashboard/data?user_id=fsirio`: cached **2.8 ms** (`refresh=1`: **9.0 ms**); **real `sleep_score` populated** from BigQuery (`2026-12-19: 55`, `2026-12-18: 82`, `2026-12-13: 83`).
  - Live RPG state (`fsirio`): `total_xp: 9844`, `level: 6`, `rank: Tempo Ranger`, `streak: 2d` (`active_today: true`), `readiness: 37/100 (RECOVER, false_green_battery=true)`, `attributes: AER 71 / PWR 76 / REC 73 / SLP 72 / DSC 42`, `boss_mission: 10k under 50m (12d left, 40.4%)`, `3` live `daily_missions`.
  - Smoke checks & hygiene: **7/7 HTTP 200** (`/health`, `/dashboard`, `/manifest.webmanifest`, `/sw.js`, `/api/v1/athlete`, `/api/v1/gamification/summary`, `/dashboard/data`); container `Up (healthy)`; **0 Firestore `UserWarning` / errors / tracebacks**; `biometric-api:rollback-prev` (`d8fb0d3ee654`) & `biometric-api:loop-13` (`7e76244c4c79`) verified.
  - Note: `pip-audit` remains blocked offline (`403` to `pypi.org` in sandbox) and should be confirmed in CI.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 10/10 | Security/Hardening: 10/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

---

## Loop #14 – Brutal README Refactor & Vector PWA Showcase

- **Hypothesis:** Replacing legacy April 2026 screenshots (~1.1 MB of obsolete PNGs) and boilerplate marketing prose with a sharp, honest README and a crisp, synthetic-data vector PWA showcase (`docs/assets/pwa-showcase.svg`) aligns first impressions with the actual platform: local-first physiology, MCP-first (20 tools), SSE streaming, and a zero-CDN Tactical RPG Android PWA.
- **Diff Summary:**
  - Deleted 5 obsolete assets under `docs/assets/screenshots/` (`telemetry-analysis.png`, `gemma-sprint-analysis.png`, `scientific-rag.png`, `api-logs.png`, `dummy.txt` — ~1.13 MB removed).
  - Created [docs/assets/pwa-showcase.svg](../assets/pwa-showcase.svg) (26.7 KB crisp vector showcase with 3 Android phone frames: `HUD · 0ms Tactical Readiness`, `BADGES · 5-Axis RPG Radar`, and `LOG · Streaming SSE Coach`, using exact `app.css` obsidian/volt tokens and 100% synthetic `athlete_1` demo data).
  - Rewrote [README.md](../../README.md) from scratch: centered hero header + BioRPG emblem + static badges, 4 core pillars, verified before/after benchmarks table, 5-minute quickstart (local-first, MCP client JSON snippet, Android PWA install, rollback-guarded Docker deploy), complete 20-tool MCP index across 4 categories, compact `flowchart LR` Mermaid diagram, security posture, `Makefile` table, and documentation index.
- **ADRs / Docs Updated:**
  - `README.md`, `docs/assets/pwa-showcase.svg`, `docs/ai-loop/BITACORA.md`, `docs/ai-loop/STATE.md`.
- **Evidence / Metrics (Before vs. After):**
  - Screenshot assets: **1.13 MB stale PNGs (4 images + dummy.txt) → 26.7 KB crisp vector SVG** (42× smaller, zero real athlete data exposed).
  - `docs/assets/pwa-showcase.svg` validated with `xml.etree.ElementTree.parse()`; **11/11 relative paths** in `README.md` verified existing (`missing=[]`); all 20 MCP tool names matched verbatim against `api/src/mcp_server.py`.
  - `pre-commit run --all-files` (including `gitleaks`, `detect-private-key`, `ruff`, `mypy`, `uv-lock-check`): **ALL PASSED (exit 0)**.
- **Score (@Evaluator):** Impact: 10/10 | Simplicity: 10/10 | Security/Hardening: 10/10 | Fun/UX: 10/10
- **Verdict:** `KEEP`

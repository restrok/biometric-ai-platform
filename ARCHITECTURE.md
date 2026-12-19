# Architecture Overview — `biometric-ai-platform`

`biometric-ai-platform` is a **local-first, single-athlete, MCP-First + Mobile-First Android PWA** sports physiology and gamified coaching platform.

## High-Level Topology

```mermaid
flowchart TD
    Agent["AI Agent / MCP Client"] -->|"X-API-Key (SSE)"| MCPAuth["MCPAuthMiddleware (Pure ASGI)"]
    MCPAuth --> MCP["MCP Server (/mcp/sse · 20 validated tools)"]

    Android["Android Chrome PWA (/dashboard · biorpg-shell-v3)"] --> SW["Service Worker (/sw.js)"]
    SW --> Sec["CORS + SecurityHeaders (CSP/HSTS) + RateLimit"]
    Sec --> API["FastAPI App (api/main.py)"]

    API --> AthleteAPI["Single-Athlete Config (GET/PUT /api/v1/athlete)"]
    API --> GamifyAPI["Gamification API (/api/v1/gamification/* + mission claims)"]
    API --> Graph["Fast Coach LangGraph + SSE (/chat/stream)"]
    API --> WebUI["Zero-CDN PWA Shell (/dashboard, /setup, /manifest.webmanifest)"]

    MCP --> Gamify["Biometric Gamification Engine (Readiness + RPG + Quests)"]
    MCP --> Retriever["TTL-Cached Retriever (write-invalidated)"]
    GamifyAPI --> Gamify
    Graph --> Retriever

    Retriever --> Storage["StorageEngine (Local default / GCP parity)"]
    AthleteAPI --> AthleteCfg["athlete.json (0o600, atomic)"]
    AthleteAPI --> Vault["LocalSecureVault (Fernet .enc, 0o700 dir)"]
    Gamify --> Storage

    Storage --> SQLite["SQLite OLTP (WAL: profile, goals, health, gamification_state, api_keys)"]
    Storage --> DuckDB["Persistent DuckDB OLAP (RLock + direct cursor dicts)"]
    Storage -.->|"STORAGE_MODE=gcp"| GCP["GCP Lakehouse (Firestore + BigQuery sleep/HRV parity)"]
```

## Core Layers

1. **Security Boundary ([ADR-0001](docs/adr/0001-repository-and-runtime-security-hardening.md)):**
   - `CORSMiddleware` (explicit origin allow-list), `SecurityHeadersMiddleware` (strict `default-src 'self'` CSP, `nosniff`, `DENY`, conditional HSTS), `RateLimitMiddleware` (sliding-window, `120 RPM` general / `30 RPM` LLM, `/health` exempt), and pure-ASGI `MCPAuthMiddleware` (constant-time `hmac.compare_digest` preserving SSE streaming).
   - `LocalSecureVault` sanitizes identifiers (`^[A-Za-z0-9_.@-]{1,128}$`), enforces directory containment, encrypts wearable OAuth tokens and LLM API keys with Fernet (`0o600` files, `0o700` dir), and never writes plaintext API keys to `system_config.json`.
   - Hardened non-root multi-stage container (`appuser`), read-only rootfs, `cap_drop: [ALL]`, `no-new-privileges`, frozen `uv.lock`, pinned Trivy scans, `gitleaks`, and `detect-private-key`.

2. **Declarative Single-Athlete Mode ([ADR-0002](docs/adr/0002-single-athlete-mode-and-declarative-config.md)):**
   - Defaults to `SINGLE_ATHLETE_MODE=true`. Configure via `api/athlete.example.json` (`athlete.json` / `ATHLETE_CONFIG_PATH`) or `PUT /api/v1/athlete` with monotonic heart rate zone validation and optional encrypted watch token import.

3. **Fast Analysis Pipeline & SSE Streaming ([ADR-0003](docs/adr/0003-analysis-pipeline-caching-and-targeted-routing.md), [ADR-0008](docs/adr/0008-sse-streaming-coach-and-quick-prompts.md)):**
   - Persistent `RLock`-guarded DuckDB connection with direct cursor-to-dict mapping (`duckdb_3queries_ms`: **62.65 ms → 6.15 ms**, 10.2× faster).
   - Thread-safe TTL cache for local biometric retrieval (`retrieve_local_ms`: cold **45.91 ms → 11.46 ms**, warm **0.316 ms**), automatically invalidated on writes.
   - Targeted LangGraph specialist fan-out (1 specialist vs. 3 for single-domain queries), `FAST_COACH_MODE` single-pass status pre-router, memory-extractor fast-skip, and `POST /chat/stream` SSE streaming (`X-Accel-Buffering: no`) with 4 1-tap quick prompt chips.

4. **Biometric Gamification Engine & Tactical Readiness ([ADR-0004](docs/adr/0004-biometric-gamification-engine.md), [ADR-0009](docs/adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md)):**
   - Pure-domain XP/level curve (`250 * (level - 1) * level`), 6 RPG ranks, Duolingo-style streaks protected by smart recovery Freeze Shields (max 2) + synced-day continuity, 11 real-data biometric badges, and 3 rolling weekly quests persisted in SQLite/Firestore (`gamification_state`).
   - Instant 0 ms Readiness Score (0–100 with Body Battery false-green guard), 5 RPG attributes (`AER/PWR/REC/SLP/DSC`), goal-driven Boss Mission countdown, and idempotent claimable Daily Micro-Missions (`POST /api/v1/gamification/missions/{mission_id}/claim`).

5. **MCP-First Server ([ADR-0005](docs/adr/0005-mcp-first-consolidation-and-hardening.md), [ADR-0009](docs/adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md)):**
   - Primary agent interface at `/mcp/sse` exposing **20 strictly validated tools** defaulting to the active single athlete, including `mcp_get_gamification_status`, `mcp_get_weekly_quests`, `mcp_daily_checkin`, `mcp_get_athlete_profile`, `mcp_get_readiness_brief`, and `mcp_claim_daily_mission`.

6. **Mobile-First Android PWA ([ADR-0006](docs/adr/0006-mobile-first-android-pwa-architecture.md)):**
   - Zero-CDN tactical obsidian/volt HUD (`api/templates/dashboard.html` — v3, `api/templates/setup.html` — zero CDN), WebAPK `manifest.webmanifest`, offline-capable Service Worker (`/sw.js`, `biorpg-shell-v3`), valid `192x192` / `512x512` PNG + SVG icons, Readiness Hero, Boss Mission card, 5-axis SVG Character Radar, Web Audio SFX/haptics, tap-to-inspect activities, and native `beforeinstallprompt` install button.

7. **Operations, Rollback Guardrails & GCP Parity ([ADR-0007](docs/adr/0007-rollback-guardrails-gcp-parity-and-async-finops.md)):**
   - Safe homelab deploys via `scripts/deploy_homelab_safe.sh` (`biometric-api:rollback-prev` snapshot, `loop-NN` tags, HTTP 200 smoke checks, automatic rollback on failure) documented in [docs/ai-loop/ROLLBACK.md](docs/ai-loop/ROLLBACK.md).
   - Non-blocking FinOps BigQuery inserts on a daemon thread, Firestore `FieldFilter` queries (zero deprecation warnings), deduplicated `sleep_history`/`hrv_history` joins in `GCPStorageEngine.get_daily_physiology()`, and Firestore `gamification_state/{user_id}` persistence.

## Architecture Decision Records

| ID | Title | Status | Loop |
| :--- | :--- | :--- | :--- |
| [0001](docs/adr/0001-repository-and-runtime-security-hardening.md) | Repository and Runtime Security Hardening Baseline | Accepted | Loop #1 |
| [0002](docs/adr/0002-single-athlete-mode-and-declarative-config.md) | Declarative Single-Athlete Mode | Accepted | Loop #2 |
| [0003](docs/adr/0003-analysis-pipeline-caching-and-targeted-routing.md) | Analysis Pipeline Caching, Persistent DuckDB & Targeted Routing | Accepted | Loop #3 |
| [0004](docs/adr/0004-biometric-gamification-engine.md) | Biometric Gamification Engine | Accepted | Loop #4 |
| [0005](docs/adr/0005-mcp-first-consolidation-and-hardening.md) | MCP-First Consolidation, Gamification Tools & ASGI Auth Hardening | Accepted | Loop #5 |
| [0006](docs/adr/0006-mobile-first-android-pwa-architecture.md) | Mobile-First Android PWA Architecture (Zero-CDN Tactical HUD) | Accepted | Loop #6 |
| [0007](docs/adr/0007-rollback-guardrails-gcp-parity-and-async-finops.md) | Rollback Guardrails, GCP Sleep/Gamification Parity & Async FinOps | Accepted | Loop #9 |
| [0008](docs/adr/0008-sse-streaming-coach-and-quick-prompts.md) | SSE Streaming Coach (`/chat/stream`) & Quick Prompt Chips | Accepted | Loop #10 |
| [0009](docs/adr/0009-tactical-readiness-rpg-attributes-and-daily-missions.md) | Tactical Readiness Score, RPG Attributes, Boss Mission & Daily Micro-Missions | Accepted | Loop #11 |

## Key Operational Notes

- Local-first by default (`STORAGE_MODE=local`, zero cloud credentials required); optional GCP Lakehouse (`STORAGE_MODE=gcp`) remains supported with sleep/HRV/gamification parity.
- Deploy safely with automatic rollback via `scripts/deploy_homelab_safe.sh` and [docs/ai-loop/ROLLBACK.md](docs/ai-loop/ROLLBACK.md).
- Continuous improvement state and metrics live in [docs/ai-loop/STATE.md](docs/ai-loop/STATE.md) and [docs/ai-loop/BITACORA.md](docs/ai-loop/BITACORA.md).

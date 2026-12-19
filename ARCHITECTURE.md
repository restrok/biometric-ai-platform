# Architecture Overview — `biometric-ai-platform`

`biometric-ai-platform` is a **local-first, single-athlete, MCP-First + Mobile-First Android PWA** sports physiology and gamified coaching platform.

## High-Level Topology

```mermaid
flowchart TD
    Agent["AI Agent / MCP Client"] -->|"X-API-Key (SSE)"| MCPAuth["MCPAuthMiddleware (Pure ASGI)"]
    MCPAuth --> MCP["MCP Server (/mcp/sse · 18 validated tools)"]

    Android["Android Chrome PWA (/dashboard)"] --> SW["Service Worker (/sw.js)"]
    SW --> Sec["CORS + SecurityHeaders (CSP/HSTS) + RateLimit"]
    Sec --> API["FastAPI App (api/main.py)"]

    API --> AthleteAPI["Single-Athlete Config (GET/PUT /api/v1/athlete)"]
    API --> GamifyAPI["Gamification API (/api/v1/gamification/*)"]
    API --> Graph["Optimized LangGraph Pipeline (targeted routing)"]
    API --> WebUI["Zero-CDN PWA Shell (/dashboard, /setup, /manifest.webmanifest)"]

    MCP --> Gamify["Biometric Gamification Engine (pure domain)"]
    MCP --> Retriever["TTL-Cached Local Retriever (write-invalidated)"]
    GamifyAPI --> Gamify
    Graph --> Retriever

    Retriever --> Storage["LocalStorageEngine"]
    AthleteAPI --> AthleteCfg["athlete.json (0o600, atomic)"]
    AthleteAPI --> Vault["LocalSecureVault (Fernet .enc, 0o700 dir)"]
    Gamify --> Storage

    Storage --> SQLite["SQLite OLTP (WAL: profile, goals, health, gamification_state, api_keys)"]
    Storage --> DuckDB["Persistent DuckDB OLAP (RLock + direct cursor dicts)"]
```

## Core Layers

1. **Security Boundary ([ADR-0001](docs/adr/0001-repository-and-runtime-security-hardening.md)):**
   - `CORSMiddleware` (explicit origin allow-list), `SecurityHeadersMiddleware` (strict `default-src 'self'` CSP, `nosniff`, `DENY`, conditional HSTS), `RateLimitMiddleware` (sliding-window, `120 RPM` general / `30 RPM` LLM, `/health` exempt), and pure-ASGI `MCPAuthMiddleware` (constant-time `hmac.compare_digest` preserving SSE streaming).
   - `LocalSecureVault` sanitizes identifiers (`^[A-Za-z0-9_.@-]{1,128}$`), enforces directory containment, encrypts wearable OAuth tokens and LLM API keys with Fernet (`0o600` files, `0o700` dir), and never writes plaintext API keys to `system_config.json`.
   - Hardened non-root multi-stage container (`appuser`), read-only rootfs, `cap_drop: [ALL]`, `no-new-privileges`, frozen `uv.lock`, pinned Trivy scans, `gitleaks`, and `detect-private-key`.

2. **Declarative Single-Athlete Mode ([ADR-0002](docs/adr/0002-single-athlete-mode-and-declarative-config.md)):**
   - Defaults to `SINGLE_ATHLETE_MODE=true`. Configure via `api/athlete.example.json` (`athlete.json` / `ATHLETE_CONFIG_PATH`) or `PUT /api/v1/athlete` with monotonic heart rate zone validation and optional encrypted watch token import.

3. **Fast Analysis Pipeline ([ADR-0003](docs/adr/0003-analysis-pipeline-caching-and-targeted-routing.md)):**
   - Persistent `RLock`-guarded DuckDB connection with direct cursor-to-dict mapping (`duckdb_3queries_ms`: **62.65 ms → 6.15 ms**, 10.2× faster).
   - Thread-safe TTL cache for local biometric retrieval (`retrieve_local_ms`: cold **45.91 ms → 11.46 ms**, warm **0.316 ms**), automatically invalidated on writes.
   - Targeted LangGraph specialist fan-out (1 specialist vs. 3 for single-domain queries), deterministic greeting/`/sync` pre-router, and memory-extractor fast-skip.

4. **Biometric Gamification Engine ([ADR-0004](docs/adr/0004-biometric-gamification-engine.md)):**
   - Pure-domain XP/level curve (`250 * (level - 1) * level`), 6 RPG ranks, Duolingo-style streaks protected by smart recovery Freeze Shields (max 2), 11 real-data biometric badges, and 3 rolling weekly quests persisted in SQLite (`gamification_state`).

5. **MCP-First Server ([ADR-0005](docs/adr/0005-mcp-first-consolidation-and-hardening.md)):**
   - Primary agent interface at `/mcp/sse` exposing 18 strictly validated tools defaulting to the active single athlete, including `mcp_get_gamification_status`, `mcp_get_weekly_quests`, `mcp_daily_checkin`, and `mcp_get_athlete_profile`.

6. **Mobile-First Android PWA ([ADR-0006](docs/adr/0006-mobile-first-android-pwa-architecture.md)):**
   - Zero-CDN tactical obsidian/volt HUD (`api/templates/dashboard.html` — 178 lines, `api/templates/setup.html` — zero CDN), WebAPK `manifest.webmanifest`, offline-capable Service Worker (`/sw.js`), valid `192x192` / `512x512` PNG + SVG icons, 4-tab layout (`HUD`, `QUESTS`, `BADGES`, `LOG`), and native `beforeinstallprompt` install button.

## Architecture Decision Records

| ID | Title | Status | Loop |
| :--- | :--- | :--- | :--- |
| [0001](docs/adr/0001-repository-and-runtime-security-hardening.md) | Repository and Runtime Security Hardening Baseline | Accepted | Loop #1 |
| [0002](docs/adr/0002-single-athlete-mode-and-declarative-config.md) | Declarative Single-Athlete Mode | Accepted | Loop #2 |
| [0003](docs/adr/0003-analysis-pipeline-caching-and-targeted-routing.md) | Analysis Pipeline Caching, Persistent DuckDB & Targeted Routing | Accepted | Loop #3 |
| [0004](docs/adr/0004-biometric-gamification-engine.md) | Biometric Gamification Engine | Accepted | Loop #4 |
| [0005](docs/adr/0005-mcp-first-consolidation-and-hardening.md) | MCP-First Consolidation, Gamification Tools & ASGI Auth Hardening | Accepted | Loop #5 |
| [0006](docs/adr/0006-mobile-first-android-pwa-architecture.md) | Mobile-First Android PWA Architecture (Zero-CDN Tactical HUD) | Accepted | Loop #6 |

## Key Operational Notes

- Local-first by default (`STORAGE_MODE=local`, zero cloud credentials required); optional GCP Lakehouse (`STORAGE_MODE=gcp`) remains supported.
- Continuous improvement state and metrics live in [docs/ai-loop/STATE.md](docs/ai-loop/STATE.md) and [docs/ai-loop/BITACORA.md](docs/ai-loop/BITACORA.md).

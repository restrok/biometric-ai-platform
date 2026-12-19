<p align="center">
  <img src="api/static/pwa/icon.svg" width="76" alt="BioRPG Emblem">
</p>

<h1 align="center">biometric-ai-platform</h1>

<p align="center">
  <strong>Local-first sports physiology engine, MCP-first AI coach, and zero-CDN Tactical RPG PWA for endurance athletes.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11">
  <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/MCP_Server-20_Tools-00E5FF?style=flat-square" alt="MCP Server 20 Tools">
  <img src="https://img.shields.io/badge/PWA-Zero--CDN_Android-C8FF00?style=flat-square&labelColor=090B0E" alt="Zero-CDN Android PWA">
  <img src="https://img.shields.io/badge/ADRs-9_Accepted-FFB020?style=flat-square" alt="9 Accepted ADRs">
  <img src="https://img.shields.io/badge/Tests-224_Passed_(55.7%25)-2EA043?style=flat-square" alt="224 Tests Passed">
</p>

<p align="center">
  <a href="#why-it-exists">Why It Exists</a> ·
  <a href="#measured-performance">Benchmarks</a> ·
  <a href="#5-minute-quickstart">Quickstart</a> ·
  <a href="#mcp-toolset-20-hardened-tools">MCP Tools</a> ·
  <a href="#architecture-at-a-glance">Architecture</a> ·
  <a href="#security-posture">Security</a>
</p>

<p align="center">
  <img src="docs/assets/pwa-showcase.svg" alt="Biometric AI Platform — Tactical RPG Android PWA (HUD, Character Sheet, Streaming SSE Coach)" width="100%">
</p>

<p align="center">
  <sub>Illustrative UI preview rendered with synthetic demo data (<code>athlete_1</code>). Zero external CDNs — exact obsidian/volt tokens from <a href="api/static/pwa/app.css"><code>app.css</code></a>.</sub>
</p>

---

## Why It Exists

Most fitness apps either drown you in disconnected charts or wrap a slow, generic LLM prompt around raw wearable numbers. **`biometric-ai-platform`** takes a different stance: **deterministic physiology first, gamified daily loop, MCP-native agent interface, and zero unnecessary cloud lock-in.**

### Four Core Pillars

- **0 ms Tactical Readiness & Honest Physiology**
  Computes a deterministic `0–100` readiness verdict *before* any LLM call runs — catching HRV suppression, fragmented sleep, ACWR spikes, and Garmin **false-green Body Battery** readings (high score with low steps). Built around the Polarized 80/20 model and the 3-Run Rule so a single noisy workout never hijacks your training plan.
- **Biometric Sports RPG (Real Data Only)**
  No fake points. XP, levels, 6 RPG ranks, Freeze-Shield streaks (max 2), a 5-axis Character Radar (`AER / PWR / REC / SLP / DSC`), a goal-driven Boss Mission countdown, claimable Daily Micro-Missions, rolling 7-day quests, and 11 unlockable badges are computed directly from your sleep, HRV, aerobic discipline, and check-ins — with optional Web Audio SFX chimes and haptics.
- **MCP-First + Fast Streaming Coach**
  Your primary interface for AI agents is a hardened `/mcp/sse` server exposing **20 strictly validated tools**. For quick human checks on mobile, `POST /chat/stream` streams concise Markdown briefs over SSE (`X-Accel-Buffering: no`, bypassing proxy buffering) with 4 one-tap prompt chips and live `TTFT` / `TOTAL` timing.
- **Local-First, Single-Athlete & Hardened**
  Runs out of the box with **SQLite (WAL) + persistent DuckDB + Fernet `LocalSecureVault`** and a single declarative `api/athlete.json` — no multi-tenant onboarding ceremony, no mandatory cloud account. Optional GCP Lakehouse parity (`STORAGE_MODE=gcp`) joins BigQuery `sleep_history`/`hrv_history` and stores `gamification_state` in Firestore.

---

## Measured Performance

Real before/after numbers recorded in [BITACORA.md](docs/ai-loop/BITACORA.md) (Loops #1–#13):

| Metric | Before | After | Gain |
| :--- | :---: | :---: | :---: |
| Coach status report (`POST /chat` → `/chat/stream`) | `36.0 s` (blocking raw text) | **`6.06 s` total / `4.68 s` TTFT** | **5.9× faster** (SSE streamed) |
| DuckDB 3-query analytical sweep | `62.65 ms` | **`6.15 ms`** | **10.2× faster** |
| Local context retrieval (cold / warm cached) | `45.91 ms` | **`11.46 ms` cold / `0.316 ms` warm** | **4.0× / 145× faster** |
| Dashboard API warm (`/dashboard/data`) | double fetch | **`2.8 ms`** | single fetch + cache |
| Web UI footprint (`dashboard.html`) | `1,888` lines + 3 CDNs | **`235` lines, 0 CDNs** (`biorpg-shell-v3`) | **87.5% smaller**, strict CSP |
| Automated verification | `175` tests (`49.7%` cov) | **`224 passed, 3 skipped` (`55.7%` cov)** | `mypy`, `ruff S`, `gitleaks` clean |

---

## 5-Minute Quickstart

### 1. Local-First (Zero Cloud Accounts)

Prerequisites: Python 3.11 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/restrok/biometric-ai-platform.git
cd biometric-ai-platform

make setup                                   # sync deps + install pre-commit hooks
cp api/.env.example api/.env                 # set LLM provider key & BIOMETRIC_API_KEY
cp api/athlete.example.json api/athlete.json # declarative single-athlete config

uv --directory api run uvicorn main:app --host 127.0.0.1 --port 8000
```

Open **`http://127.0.0.1:8000/dashboard`** for the Tactical RPG HUD or **`/setup`** for the guided zero-CDN configuration page. You can also update your athlete declaratively via `PUT /api/v1/athlete` (with monotonic heart-rate zone validation).

### 2. Connect Any MCP Client

Point your MCP client to the authenticated SSE endpoint (protected by pure-ASGI `MCPAuthMiddleware`):

```json
{
  "mcpServers": {
    "biometric-coach": {
      "url": "http://127.0.0.1:8000/mcp/sse",
      "headers": {
        "X-API-Key": "<your-BIOMETRIC_API_KEY>"
      }
    }
  }
}
```

### 3. Install as an Android App (PWA)

Serve over HTTPS (e.g., via Nginx Proxy Manager or Tailscale), open `/dashboard` in Chrome on Android, and tap **`INSTALL`**. Ships with a valid WebAPK `manifest.webmanifest`, `192×192` / `512×512` PNG + SVG icons, and an offline-capable Service Worker (`/sw.js`).

### 4. Docker & Safe Homelab Deploy (Auto-Rollback)

```bash
make docker-build
LOOP_TAG=v1 bash scripts/deploy_homelab_safe.sh
```

`deploy_homelab_safe.sh` snapshots the live image as `biometric-api:rollback-prev`, builds as non-root (`APP_UID`/`APP_GID`), validates `docker compose config`, recreates the container, and runs 7 HTTP 200 smoke checks — **auto-rolling back** if anything fails. Manual 1-command restore:

```bash
docker tag biometric-api:rollback-prev biometric-api:local-ai-loop \
  && cd ~/homelab/biometric-coach \
  && docker compose up -d --force-recreate
```

See [docs/ai-loop/ROLLBACK.md](docs/ai-loop/ROLLBACK.md) for the full runbook.

---

## MCP Toolset (20 Hardened Tools)

All tools default to the active single athlete (`SINGLE_ATHLETE_MODE=true`), enforce strict input validation, and return structured JSON payloads (or clean error objects):

| Category | Count | Tools |
| :--- | :---: | :--- |
| **Telemetry & Physiology** | 8 | `mcp_retrieve_biometric_data`, `mcp_analyze_activity_efficiency`, `mcp_analyze_activity_stages`, `mcp_query_macro_load_history`, `mcp_calculate_critical_power`, `mcp_project_training_impact`, `mcp_assess_glycogen_readiness`, `mcp_compare_shoe_biomechanics` |
| **Gamification & Readiness** | 5 | `mcp_get_readiness_brief`, `mcp_get_gamification_status`, `mcp_get_weekly_quests`, `mcp_daily_checkin`, `mcp_claim_daily_mission` |
| **Athlete, Sync & Memory** | 6 | `mcp_get_athlete_profile`, `mcp_sync_biometric_data`, `mcp_log_health_status`, `mcp_get_sport_zones`, `mcp_update_user_zones`, `mcp_save_semantic_memory` |
| **Sports Science RAG** | 1 | `mcp_search_exercise_science` |

---

## Architecture at a Glance

```mermaid
flowchart LR
    Agent["MCP Client"] -->|"X-API-Key (SSE)"| MCP["/mcp/sse · 20 tools"]
    Phone["Android PWA"] -->|"HTTPS / SW v3"| Sec["CORS · CSP · RateLimit"]
    MCP --> Auth["MCPAuthMiddleware"]
    Auth --> API["FastAPI Core"]
    Sec --> API

    API --> Athlete["Single-Athlete Config"]
    API --> Gamify["Readiness + RPG Engine"]
    API --> Stream["Fast Coach SSE (/chat/stream)"]

    Gamify --> Store["StorageEngine"]
    Stream --> Store
    Store --> Local["SQLite WAL · DuckDB · Fernet Vault"]
    Store -.->|"STORAGE_MODE=gcp"| GCP["Firestore · BigQuery Parity"]
```

Deep dive and Mermaid topology live in [ARCHITECTURE.md](ARCHITECTURE.md). Every structural decision is tracked in [docs/adr/README.md](docs/adr/README.md) (`ADR-0001` through `ADR-0009`).

---

## Security Posture

Hardened by default ([ADR-0001](docs/adr/0001-repository-and-runtime-security-hardening.md)):

- **Encrypted local vault (`LocalSecureVault`):** Wearable OAuth tokens and LLM API keys encrypted with Fernet (`0o600` files, `0o700` dir); strict identifier regex rejects path traversal. Zero plaintext keys written to `system_config.json`.
- **Edge & auth defenses:** Explicit `CORS_ALLOWED_ORIGINS` allow-list, strict `default-src 'self'` CSP on PWA routes, `nosniff`, `DENY`, conditional HSTS, sliding-window rate limiting (`120 RPM` / `30 RPM` LLM), constant-time `hmac.compare_digest` key checks, and bounded Pydantic inputs.
- **Container & supply chain:** Non-root multi-stage `Dockerfile` (`appuser`), `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, frozen `uv.lock`, pinned Trivy scans, `gitleaks`, and `detect-private-key` pre-commit gates.

---

## Development Toolchain

Requires Python 3.11, [uv](https://docs.astral.sh/uv/), and optionally Docker. Always use `uv` (never raw `pip`).

| Command | Purpose |
| :--- | :--- |
| `make setup` | Sync dependencies via `uv` and install pre-commit / commit-msg hooks |
| `make format` | Run `ruff format` and safe `ruff check --fix` auto-fixes |
| `make lint` | Run `ruff check` and strict `mypy` type checking (126 files) |
| `make test` | Run parallel `pytest-xdist` suite with coverage gate (`≥ 47%`) |
| `make security` | Check `uv.lock`, run `pip-audit`, `gitleaks`, and `ruff check --select S` |
| `make check` | Execute `lint`, `security`, and `test` together |
| `make docker-build` | Build the non-root multi-stage production image |
| `make clean` | Remove build artifacts, caches, and coverage reports |

---

## Documentation Index

- **[ARCHITECTURE.md](ARCHITECTURE.md)** — Full system topology, layers, and operational notes.
- **[docs/adr/README.md](docs/adr/README.md)** — All 9 accepted Architecture Decision Records (`0001`–`0009`).
- **[docs/ai-loop/BITACORA.md](docs/ai-loop/BITACORA.md)** — Complete loop-by-loop history, benchmarks, and evaluator scores ([State](docs/ai-loop/STATE.md)).
- **[docs/ai-loop/ROLLBACK.md](docs/ai-loop/ROLLBACK.md)** — Safe homelab deployment and 1-command rollback runbook.
- **[docs/README.md](docs/README.md)** — Detailed developer guides, database design, SRE standards, and API reference.
- **[.agents.md](.agents.md)** — Contributor and AI-agent rules (KISS/YAGNI, ADR gate, coaching adaptations).

# 0005: MCP-First Consolidation, Gamification Tools & ASGI Auth Hardening

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #5
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

In the MCP-First + PWA architecture, `/mcp/sse` is the primary interface for AI agents. Previously:
- `/mcp` was mounted directly without API-key authentication middleware.
- Existing MCP tools accepted unvalidated strings, unbounded integers/floats, and arbitrary `user_id` values with no single-athlete default.
- The new Loop #4 gamification engine (XP, streaks, badges, quests, daily check-ins) and Loop #2 declarative athlete profile were not exposed via MCP.

## Decision

Consolidate and harden the MCP server while preserving SSE streaming compatibility:

1. **Pure-ASGI `MCPAuthMiddleware` (`api/src/security/middleware.py`, `api/main.py`):**
   - Implemented as pure ASGI (`async def __call__(scope, receive, send)`) rather than `BaseHTTPMiddleware` so Server-Sent Events (SSE) streams are never buffered or broken.
   - When `AUTH_DISABLED` is false, validates `X-API-Key` using constant-time `hmac.compare_digest` against `BIOMETRIC_API_KEY` or `StorageEngine.validate_api_key()`. Returns JSON HTTP `401`/`403` on missing/invalid keys.
2. **Strict Input Validation & Single-Athlete Defaults (`api/src/mcp_server.py`):**
   - Add reusable validators: `_resolve_athlete_id`, `_validate_int`, `_validate_float`, `_validate_text`, `_validate_choice`, `_validate_zones`, and sanitized `_json_error(code, detail)`.
   - Default `user_id=None` to `get_active_athlete_id()` across all tools and reject traversal/malformed IDs, invalid enums, out-of-range bounds, and non-monotonic HR zones with structured JSON error payloads (never raw tracebacks).
3. **4 New Gamification & Profile MCP Tools (18 total):**
   - `mcp_get_gamification_status`
   - `mcp_get_weekly_quests`
   - `mcp_daily_checkin`
   - `mcp_get_athlete_profile`

## Consequences

### Positive
- Agents can read XP/levels/streaks/badges, inspect weekly quests, log daily check-ins, and inspect the declarative athlete profile via one hardened MCP interface.
- Unauthenticated requests to `/mcp/*` are blocked at the ASGI boundary without breaking SSE streaming.

### Negative
- MCP clients must pass `X-API-Key` unless `AUTH_DISABLED=true` is explicitly configured for trusted local dev.

### Mitigations
- Provide clean error responses (`401`/`403`) and document MCP headers in `README.md`.

## Verification

- `api/tests/test_mcp_server.py` testing all 4 new tools, single-athlete default resolution, strict input validation error payloads, and `MCPAuthMiddleware` (`401` / `403` / `200`).
- Full verification suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`, `pre-commit`).

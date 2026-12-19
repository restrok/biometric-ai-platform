# 0001: Repository and Runtime Security Hardening Baseline

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #1
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

The Loop #1 baseline security audit identified concrete gaps across runtime code, local secret handling, containerization, and CI/CD pipelines:

1. **Hardcoded OAuth Client IDs:** `api/src/routers/web_ui.py` and `api/templates/setup.html` embedded default Google OAuth (`188311881874-...apps.googleusercontent.com`) and Fitbit (`23BXYZ`) client IDs directly in source.
2. **Plaintext API Key Persistence:** `POST /setup/system/save` wrote `OLLAMA_API_KEY`, `OPENAI_API_KEY`, and `GOOGLE_API_KEY` in plaintext into `system_config.json` instead of using `LocalSecureVault`.
3. **Unsanitized Vault Identifiers:** `LocalSecureVault` interpolated `provider` and `user_id` directly into file paths without strict character allow-listing or containment checks against path traversal.
4. **Non-Constant-Time Master Key Comparison & Unvalidated `X-User-ID`:** `api/src/security/auth.py` used `==` instead of `hmac.compare_digest` for `BIOMETRIC_API_KEY` and accepted arbitrary `X-User-ID` strings.
5. **Missing HTTP Hardening Controls:** `api/main.py` lacked security response headers, an explicit CORS allow-list, sliding-window rate limiting, bounded request sizes (`DirectChatPayload`, `trigger_sync`, `OpenAICompletionRequest`), log rotation, and a safe loopback default for `API_HOST` / `API_RELOAD`.
6. **Container & Compose Hardening Gaps:** `api/Dockerfile` created `/root/.garminconnect` and polled `/docs` instead of `/health`; `api/.dockerignore` missed sensitive artifacts (`data/`, `*.enc`, `.vault_key`, `system_config.json`, `*.log.*`, `.env*`, `scripts/`); `docker-compose.example.yml` exposed port `8000` on all interfaces, mounted `.env` read-write, and omitted `no-new-privileges`, `cap_drop: [ALL]`, `read_only`, and `tmpfs`.
7. **Supply-Chain & Repo Hygiene Gaps:** `.github/workflows/ci.yml` pinned `aquasecurity/trivy-action@master` and ran `uv sync --all-groups` without `--frozen` / `uv lock --check`; `.github/workflows/release.yml` granted broad top-level `packages: write` and `contents: write` permissions; `.gitignore` lacked `*.log.*`, `.env.*`, `*.pem`, `*.key`, `.vault_key`, and `system_config.json`; stray tracked `test-message` remained in repo root; `api/.env.example` was missing.

## Decision

Implement a zero-new-dependency (Python stdlib + existing FastAPI/Starlette/cryptography) hardening baseline:

1. **Runtime Security Middleware (`api/src/security/middleware.py`):**
   - `get_allowed_cors_origins()`: env-configured (`CORS_ALLOWED_ORIGINS`) with explicit localhost defaults.
   - `SecurityHeadersMiddleware`: sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, `X-XSS-Protection: 0`, and conditional HSTS on HTTPS/`ENABLE_HSTS=true`.
   - `RateLimitMiddleware`: thread-safe sliding-window in-memory limiter (general `120 RPM`, LLM endpoints `30 RPM`, `/health` exempt, `Retry-After` header on HTTP `429`, configurable via env).
2. **Entrypoint Hardening (`api/main.py`):**
   - Register CORS, security headers, and rate limiting middleware (outermost CORS, headers wrapping 429s).
   - Switch to `RotatingFileHandler` with `OSError` fallback for read-only filesystems.
   - Enforce Pydantic bounds on `DirectChatPayload.message`, `trigger_sync.days_back`, and `OpenAICompletionRequest`.
   - Re-raise `HTTPException` before catching generic `Exception` in route handlers.
   - Default `__main__` host to `127.0.0.1` and `reload=False` (eliminating Bandit `S104` in `main.py`).
3. **Auth & Vault Hardening (`api/src/security/auth.py`, `api/src/utils/vault.py`):**
   - Constant-time `hmac.compare_digest` for `BIOMETRIC_API_KEY`.
   - Strict `^[A-Za-z0-9_.@-]{1,128}$` validation for `user_id` and `provider` (supporting existing email-based user IDs while rejecting `.`, `..`, and path separators) plus `Path.resolve().is_relative_to(vault_dir.resolve())` containment check and `0o700` on `vault_dir`.
4. **Secret Hygiene (`api/src/routers/web_ui.py`, `api/src/utils/config.py`, `api/templates/setup.html`):**
   - Remove hardcoded Google/Fitbit OAuth client ID defaults (default to `""`).
   - Persist `llm_api_key` encrypted in `LocalSecureVault` (`provider="llm_api_key"`, `user_id="system"`) instead of plaintext `system_config.json`; apply `0o600` to `system_config.json`; load encrypted key via `os.environ.setdefault` on startup.
5. **Container, Repo & CI Hardening:**
   - Non-root `api/Dockerfile` without `/root/.garminconnect`, `/health` healthcheck, OCI labels, hardened `api/.dockerignore`, and locked-down `docker-compose.example.yml`.
   - Expand `.gitignore`, remove `test-message`, add `api/.env.example`.
   - Add `detect-private-key` and `uv-lock-check` to `.pre-commit-config.yaml`, `uv lock --check` to `Makefile` / `api/Makefile`.
   - Pin `aquasecurity/trivy-action@0.30.0`, use `uv sync --frozen --all-groups` and `uv lock --check` in `ci.yml` and `release.yml`, and scope `release.yml` permissions per job.

## Consequences

### Positive
- Zero new third-party dependencies required; minimal surface area and KISS-compliant.
- Eliminates plaintext API keys on disk, hardcoded OAuth IDs, vault path traversal, timing side-channel on master key check, and floating CI actions.
- Hardens HTTP responses, CORS, rate limiting, container runtime, and local secret hygiene by default.

### Negative
- In-memory rate limiting is per-process and resets on restart (appropriate for a single-user local-first deployment).
- Users must supply `GOOGLE_HEALTH_CLIENT_ID` / `FITBIT_CLIENT_ID` via `.env` or UI instead of relying on embedded author defaults.

### Mitigations
- Provide clear placeholders in `api/.env.example` and `api/templates/setup.html`.
- Allow opting out of rate limiting in local load testing via `RATE_LIMIT_ENABLED=false`.

## Verification

- Automated unit & integration tests in `api/tests/test_security_hardening.py` covering headers, HSTS, CORS, rate limiting, constant-time auth, vault traversal rejection, encrypted `llm_api_key` persistence, empty OAuth defaults, and input validation.
- Full verification suite: `uv lock --check`, `ruff check`, `ruff format --check`, `mypy`, `ruff check --select S --extend-ignore S608,S104`, `pytest`, `pre-commit run --all-files`, and `pip-audit`.

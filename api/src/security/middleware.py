"""Stdlib-only HTTP security middleware: CORS helpers, security headers, and rate limiting."""

import math
import os
import threading
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

_DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:8002",
    "http://127.0.0.1:8002",
)

_LLM_PATHS: frozenset[str] = frozenset({"/chat", "/v1/chat/completions"})
_EXEMPT_PATHS: frozenset[str] = frozenset({"/health"})


def get_allowed_cors_origins() -> list[str]:
    """Returns allowed CORS origins from CORS_ALLOWED_ORIGINS env var or localhost defaults."""
    raw = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return list(_DEFAULT_CORS_ORIGINS)
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or list(_DEFAULT_CORS_ORIGINS)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attaches defensive HTTP security headers to every response."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault("X-XSS-Protection", "0")

        forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
        enable_hsts = os.getenv("ENABLE_HSTS", "false").lower() in ("true", "1", "yes")
        if forwarded_proto == "https" or enable_hsts:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Thread-safe in-memory sliding-window rate limiter for single-node deployments."""

    def __init__(
        self,
        app: ASGIApp,
        general_rpm: int | None = None,
        llm_rpm: int | None = None,
        window_seconds: float = 60.0,
        enabled: bool | None = None,
    ) -> None:
        super().__init__(app)
        self.general_rpm = (
            general_rpm if general_rpm is not None else int(os.getenv("RATE_LIMIT_RPM", "120"))
        )
        self.llm_rpm = (
            llm_rpm if llm_rpm is not None else int(os.getenv("RATE_LIMIT_LLM_RPM", "30"))
        )
        self.window_seconds = window_seconds
        self._explicit_enabled = enabled
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def _is_enabled(self) -> bool:
        if self._explicit_enabled is not None:
            return self._explicit_enabled
        return os.getenv("RATE_LIMIT_ENABLED", "true").lower() in ("true", "1", "yes")

    @staticmethod
    def _client_ip(request: Request) -> str:
        trust_proxy = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("true", "1", "yes")
        if trust_proxy:
            forwarded_for = request.headers.get("x-forwarded-for")
            if forwarded_for:
                first_hop = forwarded_for.split(",")[0].strip()
                if first_hop:
                    return first_hop
        if request.client and request.client.host:
            return request.client.host
        return "unknown"

    def reset(self) -> None:
        """Clears all recorded request timestamps (useful for tests)."""
        with self._lock:
            self._buckets.clear()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not self._is_enabled() or request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        is_llm = request.url.path in _LLM_PATHS
        bucket_kind = "llm" if is_llm else "general"
        limit = self.llm_rpm if is_llm else self.general_rpm
        if limit <= 0:
            return await call_next(request)

        client_key = (self._client_ip(request), bucket_kind)
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = self._buckets[client_key]
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if len(timestamps) >= limit:
                retry_after = max(1, math.ceil(self.window_seconds - (now - timestamps[0])))
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Try again later."},
                    headers={"Retry-After": str(retry_after)},
                )
            timestamps.append(now)

        return await call_next(request)

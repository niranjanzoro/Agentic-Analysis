from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response


class TenantRateLimiter:
    """Sliding-window per-(tenant_id, user_id) rate limiter so one tenant cannot starve others."""

    def __init__(self, *, max_requests: int = 60, window_seconds: int = 60) -> None:
        self._max_requests = max(1, max_requests)
        self._window_seconds = max(1, window_seconds)
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check_and_record(self, tenant_id: str, user_id: str) -> None:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        key = (tenant_id, user_id)
        bucket = self._events[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            raise HTTPException(
                status_code=429,
                detail={
                    "code": "rate_limit_exceeded",
                    "message": "Too many requests for this user/tenant window.",
                },
            )
        bucket.append(now)


class TenantConcurrencyLimiter:
    """Tracks active in-flight requests per tenant to prevent resource exhaustion."""

    def __init__(self, *, max_concurrent_per_tenant: int = 10) -> None:
        self._max_concurrent = max(1, max_concurrent_per_tenant)
        self._active: dict[str, int] = defaultdict(int)

    def acquire(self, tenant_id: str) -> None:
        if self._active[tenant_id] >= self._max_concurrent:
            raise HTTPException(
                status_code=429,
                detail={
                    "code": "concurrency_limit_exceeded",
                    "message": "Too many concurrent requests for this tenant.",
                },
            )
        self._active[tenant_id] += 1

    def release(self, tenant_id: str) -> None:
        if self._active[tenant_id] > 0:
            self._active[tenant_id] -= 1


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized non-voice JSON/form request bodies before parsing."""

    def __init__(self, app: Any, *, max_body_bytes: int = 1_048_576) -> None:
        super().__init__(app)
        self._max_body_bytes = max(1024, max_body_bytes)

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith("/voice/requests"):
            return await call_next(request)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > self._max_body_bytes:
                    return JSONResponse(
                        {
                            "detail": {
                                "code": "request_too_large",
                                "message": "Request body exceeds configured size limit.",
                            }
                        },
                        status_code=413,
                    )
            except ValueError:
                return JSONResponse(
                    {"detail": {"code": "invalid_content_length", "message": "Invalid Content-Length header."}},
                    status_code=400,
                )
        body = await request.body()
        if len(body) > self._max_body_bytes:
            return JSONResponse(
                {
                    "detail": {
                        "code": "request_too_large",
                        "message": "Request body exceeds configured size limit.",
                    }
                },
                status_code=413,
            )
        return await call_next(request)

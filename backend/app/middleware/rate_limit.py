"""Per-client write rate limiter for the public demo.

The API has no authentication, so anyone with the URL can write. This limits
how fast a single IP can mutate data. It is in-memory, which is correct for a
single instance; with several replicas, move the counters to Redis.

The client IP comes from ``scope["client"]``. Behind a reverse proxy, run
uvicorn with ``--proxy-headers`` so that value is the real client address.
"""

import json
import time
from collections import deque

from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_MAX_TRACKED_CLIENTS = 10_000


class WriteRateLimitMiddleware:
    def __init__(self, app: ASGIApp, limit_per_minute: int, window_seconds: int = 60) -> None:
        self.app = app
        self.limit = limit_per_minute
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or self.limit <= 0
            or scope["method"] in SAFE_METHODS
        ):
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        key = client[0] if client else "unknown"
        retry_after = self._check(key)
        if retry_after is None:
            await self.app(scope, receive, send)
            return

        body = json.dumps(
            {
                "success": False,
                "message": "Too many write requests. Please slow down and retry shortly.",
                "details": None,
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"retry-after", str(retry_after).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _check(self, key: str) -> int | None:
        """Record a hit. Return None if allowed, else seconds until a slot frees."""
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(1, int(self.window - (now - hits[0])) + 1)
        hits.append(now)
        if len(self._hits) > _MAX_TRACKED_CLIENTS:
            self._sweep(now)
        return None

    def _sweep(self, now: float) -> None:
        stale = [k for k, d in self._hits.items() if not d or now - d[-1] >= self.window]
        for k in stale:
            del self._hits[k]

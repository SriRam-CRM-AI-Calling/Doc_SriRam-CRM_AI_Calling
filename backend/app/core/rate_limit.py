import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import settings


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        self._hits.clear()

    def allow(self, key: str, limit: int, window_sec: float = 60.0) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        cutoff = now - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


rate_limiter = SlidingWindowLimiter()


async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    client_ip = request.client.host if request.client else "unknown"
    if (
        path == "/api/auth/login"
        and request.method == "POST"
        and not rate_limiter.allow(f"login:{client_ip}", settings.rate_limit_login_per_min)
    ):
        return JSONResponse({"detail": "Too many login attempts"}, status_code=429)
    if (
        path.startswith("/api/hooks/")
        or path in ("/api/voicelink/inbound", "/api/voicelink/webhook")
    ) and not rate_limiter.allow(f"hooks:{client_ip}", settings.rate_limit_hooks_per_min):
        return JSONResponse({"detail": "Hook rate limit exceeded"}, status_code=429)
    return await call_next(request)

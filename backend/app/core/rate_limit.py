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
        cutoff = now - window_sec
        if len(self._hits) > 5000:
            stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                self._hits.pop(k, None)
        q = self._hits[key]
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


rate_limiter = SlidingWindowLimiter()


def _client_ip(request: Request) -> str:
    peer_ip = request.client.host if request.client else "unknown"
    trusted = {ip.strip() for ip in settings.trusted_proxy_ips.split(",") if ip.strip()}
    if peer_ip in trusted:
        fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        if fwd:
            return fwd
    return peer_ip


async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    client_ip = _client_ip(request)
    if (
        path == "/api/auth/login"
        and request.method == "POST"
        and not rate_limiter.allow(f"login:{client_ip}", settings.rate_limit_login_per_min)
    ):
        return JSONResponse({"detail": "Too many login attempts"}, status_code=429)
    if (
        path.startswith("/api/hooks/")
        or path in ("/api/voicelink/inbound", "/api/voicelink/webhook")
    ) and not rate_limiter.allow(f"hooks:{path}:{client_ip}", settings.rate_limit_hooks_per_min):
        return JSONResponse({"detail": "Hook rate limit exceeded"}, status_code=429)
    return await call_next(request)

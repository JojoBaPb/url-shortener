"""Rate limiting: each visitor may only make so many requests per minute.

We use a "fixed window": time is cut into 60-second windows and we count requests per
visitor per window. When the window ends, the count starts again from zero. It's the
simplest scheme that works well, and it costs one Redis command per request.

With Redis, all copies of the app share one count. Without Redis, each copy keeps its
own count in memory (less exact if you run several copies, but still a good brake).
"""

import logging
import time
from collections.abc import Callable

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from app.cache import cache
from app.config import settings

log = logging.getLogger(__name__)

WINDOW_SECONDS = 60


class FixedWindowLimiter:
    def __init__(self) -> None:
        self.clock: Callable[[], float] = time.time  # tests replace this to control time
        self._memory: dict[str, tuple[int, int]] = {}  # bucket -> (window number, count)

    async def hit(self, bucket: str, limit: int) -> tuple[bool, int]:
        """Count one request. Returns (allowed?, seconds until the window resets)."""
        now = self.clock()
        window = int(now // WINDOW_SECONDS)
        retry_after = WINDOW_SECONDS - int(now % WINDOW_SECONDS)

        if cache.client is not None:
            try:
                count = await self._hit_redis(f"ratelimit:{bucket}:{window}")
                return count <= limit, retry_after
            except (RedisError, OSError):
                log.warning("Redis unavailable: rate limiting in memory instead")

        return self._hit_memory(bucket, window) <= limit, retry_after

    async def _hit_redis(self, key: str) -> int:
        # INCR and EXPIRE travel together in one round trip (a pipeline). EXPIRE makes
        # Redis delete the counter on its own once the window is over.
        async with cache.client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, WINDOW_SECONDS)
            count, _ = await pipe.execute()
        return count

    def _hit_memory(self, bucket: str, window: int) -> int:
        old_window, count = self._memory.get(bucket, (window, 0))
        count = count + 1 if old_window == window else 1
        self._memory[bucket] = (window, count)
        if len(self._memory) > 10_000:  # forget visitors from old windows
            self._memory = {b: v for b, v in self._memory.items() if v[0] == window}
        return count

    def reset(self) -> None:
        self._memory.clear()


limiter = FixedWindowLimiter()


def client_ip(request: Request) -> str:
    """Who is asking?

    Behind a reverse proxy (nginx, a cloud load balancer), every request seems to come
    from the proxy, which puts the real address in the X-Forwarded-For header. But
    anyone can send that header, so we only believe it when TRUST_PROXY_HEADERS is on,
    which you should only enable when the app is really behind a proxy.
    """
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(name: str, limit_setting: str):
    """Make a FastAPI dependency that limits a group of routes.

    `limit_setting` is the name of the setting holding requests-per-minute (0 = no limit).
    """

    async def check(request: Request) -> None:
        limit: int = getattr(settings, limit_setting)
        if limit <= 0:
            return
        allowed, retry_after = await limiter.hit(f"{name}:{client_ip(request)}", limit)
        if not allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please slow down.",
                headers={"Retry-After": str(retry_after)},
            )

    return check

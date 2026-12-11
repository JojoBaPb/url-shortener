"""Redis: a very fast in-memory store that sits in front of the database.

Two jobs:
1. Remember where each short code points ("cache-aside"), so a redirect usually never
   touches the database.
2. Count clicks in memory and write them to the database in batches (see app/clicks.py).

Redis is optional. If REDIS_URL is not set, or Redis breaks while running, every
method here quietly does nothing (or returns "not found"), and the app falls back to
the database. Slower, but nothing breaks.
"""

import json
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import settings

log = logging.getLogger(__name__)

# Redis key names, in one place.
CLICK_BUFFER = "clicks:pending"  # a hash: {link_id: clicks not yet saved in the database}
MISSING = "__missing__"  # stored for codes that don't exist (a "negative" cache entry)


def link_key(code: str) -> str:
    return f"link:{code}"


class Cache:
    def __init__(self, client: Redis | None = None) -> None:
        self.client = client

    @property
    def enabled(self) -> bool:
        return self.client is not None

    async def get_link(self, code: str) -> dict | str | None:
        """The cached link (a dict), MISSING if we know it doesn't exist, or None if unknown."""
        if not self.client:
            return None
        try:
            raw = await self.client.get(link_key(code))
        except RedisError:
            log.warning("Redis unavailable: reading link from the database instead")
            return None
        if raw is None or raw == MISSING:
            return raw
        return json.loads(raw)

    async def remember_link(self, code: str, data: dict) -> None:
        await self._set(link_key(code), json.dumps(data), settings.cache_ttl_seconds)

    async def remember_missing(self, code: str) -> None:
        # Short TTL: if someone creates this code soon, we don't want to block it for long.
        await self._set(link_key(code), MISSING, settings.negative_cache_ttl_seconds)

    async def forget(self, code: str) -> None:
        """Call this whenever a link changes, so nobody gets an out-of-date answer."""
        if not self.client:
            return
        try:
            await self.client.delete(link_key(code))
        except RedisError:
            log.warning("Redis unavailable: could not forget %s", code)

    async def add_click(self, link_id: int) -> bool:
        """Count one click in Redis. Returns False if the caller must count it in the DB."""
        if not self.client:
            return False
        try:
            await self.client.hincrby(CLICK_BUFFER, str(link_id), 1)
            return True
        except RedisError:
            log.warning("Redis unavailable: counting click in the database instead")
            return False

    async def pending_clicks(self, link_id: int) -> int:
        """Clicks counted in Redis but not yet written to the database."""
        if not self.client:
            return 0
        try:
            value = await self.client.hget(CLICK_BUFFER, str(link_id))
        except RedisError:
            return 0
        return int(value or 0)

    async def drop_pending_clicks(self, link_id: int) -> None:
        if not self.client:
            return
        try:
            await self.client.hdel(CLICK_BUFFER, str(link_id))
        except RedisError:
            log.warning("Redis unavailable: could not drop pending clicks for %s", link_id)

    async def _set(self, name: str, value: str, ttl_seconds: int) -> None:
        if not self.client:
            return
        try:
            await self.client.set(name, value, ex=ttl_seconds)
        except RedisError:
            log.warning("Redis unavailable: not caching %s", name)


# One shared Cache for the whole app. The lifespan in app/main.py connects it to Redis.
cache = Cache()


def connect_redis() -> Redis | None:
    if not settings.redis_url:
        return None
    return Redis.from_url(settings.redis_url, decode_responses=True)

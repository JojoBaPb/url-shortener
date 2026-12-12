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
from datetime import date, datetime

try:
    from datetime import UTC  # type: ignore[attr-defined]
except ImportError:
    from datetime import timezone as _timezone

    UTC = _timezone.utc  # noqa: UP017

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import settings

log = logging.getLogger(__name__)

# Redis key names, in one place.
CLICK_BUFFER = "clicks:pending"  # a hash: {link_id: clicks not yet saved in the database}
MISSING = "__missing__"  # stored for codes that don't exist (a "negative" cache entry)


def link_key(code: str) -> str:
    return f"link:{code}"


def click_field(link_id: int, day: date) -> str:
    return f"{link_id}:{day.isoformat()}"


def parse_click_field(field: str) -> tuple[int, date]:
    """ "42:2026-11-13" -> (42, that day). A field from before stage 10 has no day ("42");
    those clicks are counted as today."""
    link_id, _, day = field.partition(":")
    return int(link_id), (date.fromisoformat(day) if day else datetime.now(UTC).date())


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

    async def add_click(self, link_id: int, day: date) -> bool:
        """Count one click in Redis. Returns False if the caller must count it in the DB.

        Each field of the buffer is "<link id>:<day>", e.g. "42:2026-11-13", so the flush
        can also fill in the per-day history.
        """
        if not self.client:
            return False
        try:
            await self.client.hincrby(CLICK_BUFFER, click_field(link_id, day), 1)
            return True
        except RedisError:
            log.warning("Redis unavailable: counting click in the database instead")
            return False

    async def pending_by_day(self, link_id: int) -> dict[date, int]:
        """Clicks counted in Redis but not yet written to the database, per day."""
        if not self.client:
            return {}
        try:
            fields = await self._fields_of(link_id)
        except RedisError:
            return {}
        result: dict[date, int] = {}
        for field, value in fields.items():
            day = parse_click_field(field)[1]
            result[day] = result.get(day, 0) + int(value)
        return result

    async def pending_clicks(self, link_id: int) -> int:
        return sum((await self.pending_by_day(link_id)).values())

    async def drop_pending_clicks(self, link_id: int) -> None:
        if not self.client:
            return
        try:
            fields = await self._fields_of(link_id)
            if fields:
                await self.client.hdel(CLICK_BUFFER, *fields)
        except RedisError:
            log.warning("Redis unavailable: could not drop pending clicks for %s", link_id)

    async def _fields_of(self, link_id: int) -> dict[str, str]:
        """All buffer fields for one link: "<id>:<day>" ones, plus a stage-07 style "<id>"."""
        fields = {
            field: value
            async for field, value in self.client.hscan_iter(CLICK_BUFFER, match=f"{link_id}:*")
        }
        old_style = await self.client.hget(CLICK_BUFFER, str(link_id))
        if old_style is not None:
            fields[str(link_id)] = old_style
        return fields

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

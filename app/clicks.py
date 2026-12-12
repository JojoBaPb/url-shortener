"""Write the clicks counted in Redis into the database, in batches.

Why batch? A popular link might get 1,000 clicks a second. One UPDATE per click is
1,000 database writes a second. Counting in Redis and saving every few seconds turns
that into ONE write per link per flush.

How a flush works, step by step:
1. Take a lock, so two copies of the app never flush at the same time.
2. RENAME the live buffer to a private name. RENAME is atomic: new clicks that arrive
   during the flush go into a brand-new buffer, so nothing is counted twice or lost.
3. Read the private buffer and add each number to the database in one transaction.
4. Only after the database has saved them, delete the private buffer.
If the app crashes between 3 and 4, the private buffer is still there and the next
flush picks it up (step 2 also looks for leftovers). The worst case is that a few
clicks get counted twice after a crash, never that they are lost.
"""

import asyncio
import logging
import uuid

from redis.exceptions import RedisError, ResponseError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import models
from app.cache import CLICK_BUFFER, Cache
from app.observability import CLICKS_FLUSHED

log = logging.getLogger(__name__)

FLUSHING_PREFIX = "clicks:flushing:"
LOCK = "clicks:flush-lock"
LOCK_SECONDS = 30


async def flush_clicks(cache: Cache, session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Move pending clicks from Redis into the database. Returns how many were saved."""
    client = cache.client
    if client is None:
        return 0
    if not await client.set(LOCK, "1", nx=True, ex=LOCK_SECONDS):
        return 0  # another copy of the app is flushing right now
    try:
        batches = [name async for name in client.scan_iter(f"{FLUSHING_PREFIX}*")]
        mine = f"{FLUSHING_PREFIX}{uuid.uuid4().hex}"
        try:
            await client.rename(CLICK_BUFFER, mine)
            batches.append(mine)
        except ResponseError:
            pass  # "no such key": nobody clicked since the last flush

        saved = 0
        for name in batches:
            counts = await client.hgetall(name)
            if counts:
                async with session_factory() as db:
                    for link_id, clicks in counts.items():
                        await db.execute(
                            update(models.URL)
                            .where(models.URL.id == int(link_id))
                            .values(clicks=models.URL.clicks + int(clicks))
                        )
                    await db.commit()
                saved += sum(int(c) for c in counts.values())
            await client.delete(name)
        CLICKS_FLUSHED.inc(saved)
        return saved
    finally:
        await client.delete(LOCK)


async def flush_forever(
    cache: Cache, session_factory: async_sessionmaker[AsyncSession], interval_seconds: float
) -> None:
    """Background task started by the app: flush, sleep, repeat, until cancelled."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            saved = await flush_clicks(cache, session_factory)
            if saved:
                log.info("Saved %d buffered clicks", saved)
        except (RedisError, OSError):
            log.warning("Click flush failed (Redis or database unavailable); will retry")
        except Exception:
            log.exception("Unexpected error while flushing clicks; will retry")

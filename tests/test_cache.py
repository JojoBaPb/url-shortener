"""Tests for the Redis layer: caching, buffered clicks, and falling back when Redis breaks."""

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, select

from app import keygen, models
from app.cache import CLICK_BUFFER, MISSING, cache, link_key
from app.clicks import LOCK, flush_clicks
from app.database import SessionLocal, engine


@pytest.fixture
async def cache_mode(redis_client):
    """Override from conftest: every test in this file runs WITH Redis."""
    cache.client = redis_client
    yield "with-redis"
    cache.client = None


@pytest.fixture
def count_queries():
    """Counts the SQL statements sent to the database while a test runs."""
    counter = {"n": 0}

    def on_query(*_args):
        counter["n"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on_query)
    yield counter
    event.remove(engine.sync_engine, "before_cursor_execute", on_query)


async def saved_clicks(key: str) -> int:
    async with SessionLocal() as db:
        link = (await db.execute(select(models.URL).where(models.URL.key == key))).scalar_one()
        return link.clicks


async def test_second_redirect_never_touches_the_database(client, created, count_queries):
    await client.get(f"/{created['key']}")  # miss: reads the database, fills the cache
    count_queries["n"] = 0

    response = await client.get(f"/{created['key']}")  # hit

    assert response.status_code == 302
    assert count_queries["n"] == 0


async def test_unknown_codes_are_remembered_as_missing(client, redis_client, count_queries):
    assert (await client.get("/noSuchCode")).status_code == 404
    assert await redis_client.get(link_key("noSuchCode")) == MISSING
    count_queries["n"] = 0

    assert (await client.get("/noSuchCode")).status_code == 404
    assert count_queries["n"] == 0


async def test_creating_a_link_clears_an_old_missing_entry(client, monkeypatch):
    assert (await client.get("/brandNw")).status_code == 404  # now cached as missing
    monkeypatch.setattr(keygen, "create_random_key", lambda length=7: "brandNw")

    await client.post("/api/links", json={"target_url": "https://example.com/new"})

    assert (await client.get("/brandNw")).status_code == 302


async def test_clicks_wait_in_redis_until_flushed(client, created, owner):
    for _ in range(5):
        await client.get(f"/{created['key']}")

    assert await saved_clicks(created["key"]) == 0  # not in the database yet...
    stats = await client.get(f"/api/links/{created['key']}", headers=owner)
    assert stats.json()["clicks"] == 5  # ...but stats already count them

    assert await flush_clicks(cache, SessionLocal) == 5

    assert await saved_clicks(created["key"]) == 5
    stats = await client.get(f"/api/links/{created['key']}", headers=owner)
    assert stats.json()["clicks"] == 5  # not double-counted


async def test_flush_recovers_clicks_from_a_crashed_flush(client, created, redis_client):
    await client.get(f"/{created['key']}")
    link_id = next(iter(await redis_client.hgetall(CLICK_BUFFER)))
    # Pretend a previous flush renamed its batch and then crashed.
    await redis_client.hset("clicks:flushing:crashed", link_id, 3)

    await flush_clicks(cache, SessionLocal)

    assert await saved_clicks(created["key"]) == 4
    assert await redis_client.keys("clicks:flushing:*") == []


async def test_only_one_flush_runs_at_a_time(client, created, redis_client):
    await client.get(f"/{created['key']}")
    await redis_client.set(LOCK, "1")  # someone else is flushing

    assert await flush_clicks(cache, SessionLocal) == 0
    assert await saved_clicks(created["key"]) == 0


async def test_delete_wipes_the_cache_and_pending_clicks(client, created, owner, redis_client):
    await client.get(f"/{created['key']}")
    assert await redis_client.get(link_key(created["key"])) is not None

    await client.delete(f"/api/links/{created['key']}", headers=owner)

    assert await redis_client.get(link_key(created["key"])) is None
    assert await redis_client.hgetall(CLICK_BUFFER) == {}


class BrokenRedis:
    """Behaves like a Redis server that has crashed: every command fails."""

    def __getattr__(self, name):
        async def fail(*args, **kwargs):
            raise RedisConnectionError("Redis is down")

        return fail


async def test_app_keeps_working_when_redis_is_down(client, created, owner):
    cache.client = BrokenRedis()

    response = await client.get(f"/{created['key']}")

    assert response.status_code == 302
    assert await saved_clicks(created["key"]) == 1  # counted in the database instead


async def test_the_app_flushes_clicks_in_the_background(created, redis_client, monkeypatch):
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from app import main

    cache.client = None
    monkeypatch.setattr(main, "connect_redis", lambda: redis_client)
    monkeypatch.setattr(main.settings, "click_flush_interval_seconds", 0.05)
    monkeypatch.setattr(redis_client, "aclose", _do_nothing)  # the fixture closes it later

    async with main.lifespan(main.app):  # start the app like uvicorn would
        async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as c:
            await c.get(f"/{created['key']}")
        await asyncio.sleep(0.3)  # a few flush intervals
        assert await saved_clicks(created["key"]) == 1

    assert cache.client is None  # shutdown disconnected Redis


async def _do_nothing():
    return None


async def test_clicks_buffered_before_stage_10_are_still_saved(client, created, redis_client):
    # Before stage 10 the buffer field was just "<link id>", without a day.
    async with SessionLocal() as db:
        link_id = (
            await db.execute(select(models.URL.id).where(models.URL.key == created["key"]))
        ).scalar_one()
    await redis_client.hset(CLICK_BUFFER, str(link_id), 2)

    assert await flush_clicks(cache, SessionLocal) == 2
    assert await saved_clicks(created["key"]) == 2

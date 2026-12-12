"""Shared test setup.

Tests use a throwaway SQLite file by default, so they run anywhere with no database
installed. To run the same tests against PostgreSQL, set DATABASE_URL before running
pytest (CI does this).
"""

import os
import tempfile
from pathlib import Path

# This must happen BEFORE the app is imported, because app.config reads it at import time.
# An empty DATABASE_URL counts as "not set" (CI passes an empty value for the SQLite run).
if not os.environ.get("DATABASE_URL"):
    _test_db = Path(tempfile.mkdtemp()) / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_test_db.as_posix()}"

import fakeredis  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

from app.cache import cache  # noqa: E402
from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.rate_limit import limiter  # noqa: E402


@pytest.fixture(autouse=True)
async def fresh_database():
    """Every test starts with empty tables, so tests can't affect each other."""
    limiter.reset()  # and with fresh rate-limit counters
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    # Close pooled connections so the next test (which gets a new event loop) starts clean.
    await engine.dispose()


@pytest.fixture
async def redis_client():
    """A clean Redis: a real one if TEST_REDIS_URL is set (CI), otherwise an in-memory fake."""
    url = os.environ.get("TEST_REDIS_URL")
    client = (
        Redis.from_url(url, decode_responses=True)
        if url
        else fakeredis.FakeAsyncRedis(decode_responses=True)
    )
    await client.flushdb()
    yield client
    await client.aclose()


@pytest.fixture(params=["database-only", "with-redis"])
async def cache_mode(request, redis_client):
    """Every test that uses `client` runs TWICE: without Redis and with Redis.

    Both runs must pass, which proves the cache never changes what users see.
    """
    if request.param == "with-redis":
        cache.client = redis_client
    yield request.param
    cache.client = None


@pytest.fixture
async def client(cache_mode):
    """An HTTP client that talks to the app in memory: no server, no network."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def created(client):
    """A link that already exists, for tests that need one."""
    response = await client.post("/api/links", json={"target_url": "https://example.com/page"})
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def owner(created):
    """Headers that prove we own `created`."""
    return {"X-Secret-Key": created["secret_key"]}

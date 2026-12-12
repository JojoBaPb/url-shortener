"""Custom aliases, expiry, per-day click history, data export and purging.

Uses `client`, so every test runs with and without Redis.
"""

from datetime import timedelta

from sqlalchemy import func, select, update

from app import crud, models
from app.cache import cache
from app.clicks import flush_clicks
from app.database import SessionLocal
from app.maintenance import purge_expired


async def create(client, **extra):
    response = await client.post("/api/links", json={"target_url": "https://example.com", **extra})
    return response


def travel_in_time(monkeypatch, days: float):
    """Make the app believe it is `days` days later than now."""
    real_now = crud.utcnow()
    monkeypatch.setattr(crud, "utcnow", lambda: real_now + timedelta(days=days))


# --- custom aliases -------------------------------------------------------------------


async def test_a_custom_alias_becomes_the_short_code(client):
    response = await create(client, alias="my-cv")

    assert response.status_code == 201
    assert response.json()["key"] == "my-cv"
    assert (await client.get("/my-cv")).status_code == 302


async def test_a_taken_alias_is_a_409_conflict(client):
    await create(client, alias="my-cv")
    response = await create(client, alias="my-cv")
    assert response.status_code == 409


async def test_unusable_aliases_are_refused(client):
    for alias in ["ab", "has space", "docs", "x" * 33, "bad/slash"]:
        assert (await create(client, alias=alias)).status_code == 422, alias


# --- expiry ---------------------------------------------------------------------------


async def test_links_work_until_they_expire(client, monkeypatch):
    link = (await create(client, expires_in_days=7)).json()
    assert link["expires_at"] is not None
    assert (await client.get(f"/{link['key']}")).status_code == 302  # also fills the cache

    travel_in_time(monkeypatch, days=8)

    response = await client.get(f"/{link['key']}")
    assert response.status_code == 410
    assert "expired" in response.text


async def test_expiry_must_be_sensible(client):
    assert (await create(client, expires_in_days=0)).status_code == 422
    assert (await create(client, expires_in_days=5000)).status_code == 422


# --- click history --------------------------------------------------------------------


async def test_click_history_counts_today(client, created, owner):
    for _ in range(3):
        await client.get(f"/{created['key']}")

    history = (await client.get(f"/api/links/{created['key']}/clicks?days=7", headers=owner)).json()

    assert len(history["days"]) == 7
    assert history["days"][0]["day"] == crud.utcnow().date().isoformat()  # newest first
    assert history["days"][0]["clicks"] == 3
    assert all(day["clicks"] == 0 for day in history["days"][1:])


async def test_click_history_is_the_same_after_a_flush(client, created, owner):
    for _ in range(2):
        await client.get(f"/{created['key']}")
    await flush_clicks(cache, SessionLocal)  # does nothing without Redis

    history = (await client.get(f"/api/links/{created['key']}/clicks", headers=owner)).json()
    assert history["days"][0]["clicks"] == 2

    async with SessionLocal() as db:
        saved = await db.scalar(select(func.sum(models.LinkDailyClicks.clicks)))
    assert saved == 2  # the per-day rows are in the database now


async def test_click_history_needs_the_secret(client, created):
    assert (await client.get(f"/api/links/{created['key']}/clicks")).status_code == 401


# --- GDPR: access and erasure ---------------------------------------------------------


async def test_export_contains_everything_except_the_secret(client, created, owner):
    await client.get(f"/{created['key']}")

    export = (await client.get(f"/api/links/{created['key']}/export", headers=owner)).json()

    assert export["link"]["key"] == created["key"]
    assert export["link"]["clicks"] == 1
    assert export["daily_clicks"][0]["clicks"] == 1
    assert "no IP addresses" in export["what_we_store"]
    assert created["secret_key"] not in str(export)


async def test_deleting_a_link_deletes_its_history_too(client, created, owner):
    await client.get(f"/{created['key']}")
    await flush_clicks(cache, SessionLocal)

    await client.delete(f"/api/links/{created['key']}", headers=owner)

    async with SessionLocal() as db:
        left = await db.scalar(select(func.count()).select_from(models.LinkDailyClicks))
    assert left == 0


async def test_purge_removes_only_long_expired_links(client):
    old = (await create(client, alias="old-one")).json()
    recent = (await create(client, alias="recent")).json()
    forever = (await create(client, alias="forever")).json()
    async with SessionLocal() as db:
        now = crud.utcnow()
        for key, expired_days_ago in [(old["key"], 40), (recent["key"], 5)]:
            await db.execute(
                update(models.URL)
                .where(models.URL.key == key)
                .values(expires_at=now - timedelta(days=expired_days_ago))
            )
        await db.commit()

    assert await purge_expired(grace_days=30) == 1

    async with SessionLocal() as db:
        keys = set((await db.scalars(select(models.URL.key))).all())
    assert keys == {recent["key"], forever["key"]}

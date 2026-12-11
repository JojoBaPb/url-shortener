"""Tests for the database layer (app/crud.py), below the HTTP API."""

import pytest
from sqlalchemy import select

from app import crud, keygen, models, schemas
from app.database import SessionLocal

NEW_LINK = schemas.URLCreate(target_url="https://example.com")


def _keys_in_order(monkeypatch, keys):
    """Make create_random_key return these keys, one per call, in this order."""
    queue = iter(keys)
    monkeypatch.setattr(keygen, "create_random_key", lambda length=7: next(queue))


async def test_a_taken_key_is_retried_with_a_new_one(monkeypatch):
    # The 2nd link first gets the same key as the 1st. The database refuses it,
    # so crud must roll back and try again with the next key.
    _keys_in_order(monkeypatch, ["sameKey", "sameKey", "freshKy"])
    monkeypatch.setattr(
        keygen, "create_unique_random_key", lambda length=12: keygen.secrets.token_hex(8)
    )

    async with SessionLocal() as db:
        first = await crud.create_db_url(db, NEW_LINK)
        first_key = first.key  # read it now: a rollback expires objects held by the session
        second = await crud.create_db_url(db, NEW_LINK)

    assert first_key == "sameKey"
    assert second.key == "freshKy"


async def test_gives_up_after_too_many_collisions(monkeypatch):
    _keys_in_order(monkeypatch, ["sameKey"] * (crud.MAX_KEY_ATTEMPTS + 1))
    monkeypatch.setattr(
        keygen, "create_unique_random_key", lambda length=12: keygen.secrets.token_hex(8)
    )

    async with SessionLocal() as db:
        await crud.create_db_url(db, NEW_LINK)
        with pytest.raises(crud.KeyGenerationError):
            await crud.create_db_url(db, NEW_LINK)


async def test_new_links_get_defaults_from_the_database():
    async with SessionLocal() as db:
        created = await crud.create_db_url(db, NEW_LINK)
        row = (await db.execute(select(models.URL).where(models.URL.id == created.id))).scalar_one()

    assert row.clicks == 0
    assert row.is_active is True
    assert row.created_at is not None

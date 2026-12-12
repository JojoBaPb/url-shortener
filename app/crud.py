"""Database operations. Routes call these; these never know about HTTP."""

from datetime import date, datetime, timedelta

try:
    from datetime import UTC  # type: ignore[attr-defined]
except ImportError:
    from datetime import timezone as _timezone

    UTC = _timezone.utc  # noqa: UP017

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import keygen, models, security

# How many fresh keys to try if a new key happens to be taken already.
MAX_KEY_ATTEMPTS = 5


class KeyGenerationError(RuntimeError):
    """Every attempt produced a key that already exists (should never happen)."""


class AliasTakenError(ValueError):
    """Someone already uses the custom alias that was asked for."""


def utcnow() -> datetime:
    """The current time in UTC. One function, so tests can pretend it's another time."""
    return datetime.now(UTC)


def as_utc(moment: datetime | None) -> datetime | None:
    """SQLite gives datetimes back without a timezone; we always store UTC, so add it."""
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment


def is_expired(link: models.URL) -> bool:
    return link.expires_at is not None and as_utc(link.expires_at) <= utcnow()


async def get_link_by_key(db: AsyncSession, key: str) -> models.URL | None:
    result = await db.execute(select(models.URL).where(models.URL.key == key))
    return result.scalars().first()


async def create_link(
    db: AsyncSession,
    target_url: str,
    alias: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[models.URL, str]:
    """Save a new link. Returns the link AND its plain secret.

    The plain secret exists only in memory, here, for this one response. The database
    only ever sees its fingerprint.

    We don't ask "is this key free?" first: between asking and saving, another request
    could take it. Instead we just try to save, and the unique index in the database
    refuses duplicates. A random key is then retried; a custom alias can't be, so the
    caller gets AliasTakenError.
    """
    attempts = 1 if alias else MAX_KEY_ATTEMPTS
    for _ in range(attempts):
        secret = security.new_secret()
        link = models.URL(
            target_url=target_url,
            key=alias or keygen.create_random_key(),
            secret_hash=security.hash_secret(secret),
            expires_at=expires_at,
        )
        db.add(link)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            continue
        await db.refresh(link)
        return link, secret
    if alias:
        raise AliasTakenError(alias)
    raise KeyGenerationError(f"No free key after {MAX_KEY_ATTEMPTS} attempts")


async def add_clicks(db: AsyncSession, link_id: int, day: date, clicks: int) -> None:
    """Add clicks to a link's total AND to its row for that day. Caller commits.

    Both updates are done BY THE DATABASE (`clicks = clicks + n`), so two at the same
    time can never overwrite each other.
    """
    result = await db.execute(
        update(models.URL).where(models.URL.id == link_id).values(clicks=models.URL.clicks + clicks)
    )
    if result.rowcount == 0:
        return  # the link was deleted meanwhile: nothing to count, and no orphan day rows

    # "Upsert": insert the day's row, or if it already exists, add to it.
    # PostgreSQL and SQLite both support this (ON CONFLICT ... DO UPDATE), with
    # slightly different Python helpers.
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(models.LinkDailyClicks).values(link_id=link_id, day=day, clicks=clicks)
    statement = statement.on_conflict_do_update(
        index_elements=["link_id", "day"],
        set_={"clicks": models.LinkDailyClicks.clicks + statement.excluded.clicks},
    )
    await db.execute(statement)


async def record_click(db: AsyncSession, link_id: int) -> None:
    """Count one click straight into the database (used when Redis isn't available)."""
    await add_clicks(db, link_id, utcnow().date(), 1)
    await db.commit()


async def daily_clicks(db: AsyncSession, link_id: int, since: date) -> dict[date, int]:
    result = await db.execute(
        select(models.LinkDailyClicks.day, models.LinkDailyClicks.clicks).where(
            models.LinkDailyClicks.link_id == link_id, models.LinkDailyClicks.day >= since
        )
    )
    return {row.day: row.clicks for row in result}


async def set_active(db: AsyncSession, link: models.URL, is_active: bool) -> models.URL:
    link.is_active = is_active
    await db.commit()
    await db.refresh(link)
    return link


async def delete_link(db: AsyncSession, link: models.URL) -> None:
    """Permanently removes the link. ON DELETE CASCADE removes its daily history too."""
    await db.delete(link)
    await db.commit()


async def purge_expired(db: AsyncSession, grace_days: int) -> list[tuple[int, str]]:
    """Delete links that expired more than `grace_days` ago. Returns their (id, key)."""
    cutoff = utcnow() - timedelta(days=grace_days)
    result = await db.execute(
        select(models.URL.id, models.URL.key).where(
            models.URL.expires_at.is_not(None), models.URL.expires_at < cutoff
        )
    )
    expired = [(row.id, row.key) for row in result]
    if expired:
        await db.execute(delete(models.URL).where(models.URL.id.in_([i for i, _ in expired])))
        await db.commit()
    return expired

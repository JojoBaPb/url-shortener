"""Database operations. Routes call these; these never know about HTTP."""

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import keygen, models, security

# How many fresh keys to try if a new key happens to be taken already.
MAX_KEY_ATTEMPTS = 5


class KeyGenerationError(RuntimeError):
    """Every attempt produced a key that already exists (should never happen)."""


async def get_link_by_key(db: AsyncSession, key: str) -> models.URL | None:
    result = await db.execute(select(models.URL).where(models.URL.key == key))
    return result.scalars().first()


async def create_link(db: AsyncSession, target_url: str) -> tuple[models.URL, str]:
    """Save a new link with a random key. Returns the link AND its plain secret.

    The plain secret exists only in memory, here, for this one response. The database
    only ever sees its fingerprint.

    We don't ask "is this key free?" first: between asking and saving, another request
    could take it. Instead we just try to save, and the unique index in the database
    refuses duplicates. If that happens, we roll back and try a new key.
    """
    for _ in range(MAX_KEY_ATTEMPTS):
        secret = security.new_secret()
        link = models.URL(
            target_url=target_url,
            key=keygen.create_random_key(),
            secret_hash=security.hash_secret(secret),
        )
        db.add(link)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            continue
        await db.refresh(link)
        return link, secret
    raise KeyGenerationError(f"No free key after {MAX_KEY_ATTEMPTS} attempts")


async def record_click(db: AsyncSession, link_id: int) -> None:
    """Add one click in a single UPDATE, done by the database itself.

    The old code did `clicks = clicks + 1` in Python: read the number, add one, write it
    back. Two visitors at the same moment both read 10 and both wrote 11, so one click
    vanished. `SET clicks = clicks + 1` is atomic: the database never loses one.
    """
    await db.execute(
        update(models.URL).where(models.URL.id == link_id).values(clicks=models.URL.clicks + 1)
    )
    await db.commit()


async def set_active(db: AsyncSession, link: models.URL, is_active: bool) -> models.URL:
    link.is_active = is_active
    await db.commit()
    await db.refresh(link)
    return link


async def delete_link(db: AsyncSession, link: models.URL) -> None:
    """Permanently removes the link from the database (right to be forgotten)."""
    await db.delete(link)
    await db.commit()

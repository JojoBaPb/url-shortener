from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import keygen, models, schemas

# How many fresh keys to try if a new key happens to be taken already.
MAX_KEY_ATTEMPTS = 5


class KeyGenerationError(RuntimeError):
    """Every attempt produced a key that already exists (should never happen)."""


async def get_db_url_by_key(db: AsyncSession, key: str) -> models.URL | None:
    result = await db.execute(select(models.URL).where(models.URL.key == key))
    return result.scalars().first()


async def get_db_url_by_secret_key(db: AsyncSession, secret_key: str) -> models.URL | None:
    """Retrieves a URL record using the private secret key."""
    result = await db.execute(select(models.URL).where(models.URL.secret_key == secret_key))
    return result.scalars().first()


async def create_db_url(db: AsyncSession, url: schemas.URLCreate) -> models.URL:
    """Save a new link with a random key.

    We don't ask "is this key free?" first: between asking and saving, another request
    could take it. Instead we just try to save, and the unique index in the database
    refuses duplicates. If that happens, we roll back and try a new key.
    """
    for _ in range(MAX_KEY_ATTEMPTS):
        db_url = models.URL(
            target_url=str(url.target_url),
            key=keygen.create_random_key(),
            secret_key=keygen.create_unique_random_key(),
        )
        db.add(db_url)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            continue
        await db.refresh(db_url)
        return db_url
    raise KeyGenerationError(f"No free key after {MAX_KEY_ATTEMPTS} attempts")


async def record_click(db: AsyncSession, url_id: int) -> None:
    """Add one click in a single UPDATE, done by the database itself.

    The old code did `clicks = clicks + 1` in Python: read the number, add one, write it
    back. Two visitors at the same moment both read 10 and both wrote 11, so one click
    vanished. `SET clicks = clicks + 1` is atomic: the database never loses one.
    """
    await db.execute(
        update(models.URL).where(models.URL.id == url_id).values(clicks=models.URL.clicks + 1)
    )
    await db.commit()


async def delete_db_url(db: AsyncSession, secret_key: str) -> bool:
    """Permanently removes a URL record from the database (right to be forgotten)."""
    db_url = await get_db_url_by_secret_key(db, secret_key)
    if db_url:
        await db.delete(db_url)
        await db.commit()
        return True
    return False

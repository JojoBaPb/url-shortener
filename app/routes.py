"""HTTP routes.

api_router      /api/links/...   create and manage links (JSON)
legacy_router   /create          the old endpoint, kept so old clients don't break
redirect_router /{key}           the public short links; registered LAST
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, Security, status
from fastapi.responses import RedirectResponse
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, keygen, models, schemas, security
from app.cache import MISSING, cache
from app.database import get_db_session
from app.observability import LINKS_CREATED, REDIRECTS
from app.rate_limit import rate_limit

api_router = APIRouter(prefix="/api/links", tags=["links"])

# Shared limits: creating is limited more strictly than managing your own links.
limit_create = Depends(rate_limit("create", "create_rate_limit_per_minute"))
limit_manage = Depends(rate_limit("manage", "manage_rate_limit_per_minute"))
legacy_router = APIRouter(tags=["legacy"])
redirect_router = APIRouter(tags=["redirect"])

# The secret travels in a header, never in the URL. URLs end up in browser history,
# server logs, proxy logs and analytics tools; headers don't.
secret_header = APIKeyHeader(
    name="X-Secret-Key",
    auto_error=False,
    description="The secret_key you received when the link was created.",
)


async def get_owned_link(
    key: str,
    secret: str | None = Security(secret_header),
    db: AsyncSession = Depends(get_db_session),
) -> models.URL:
    """Dependency: the link named in the URL, but only if the caller proves they own it."""
    if not secret:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Missing X-Secret-Key header")
    link = await crud.get_link_by_key(db, key)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Link not found")
    if not security.secret_matches(secret, link.secret_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Wrong secret key")
    return link


@api_router.post(
    "",
    response_model=schemas.LinkCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[limit_create],
)
async def create_link(payload: schemas.LinkCreate, db: AsyncSession = Depends(get_db_session)):
    expires_at = None
    if payload.expires_in_days:
        expires_at = crud.utcnow() + timedelta(days=payload.expires_in_days)
    try:
        link, secret = await crud.create_link(
            db, str(payload.target_url), alias=payload.alias, expires_at=expires_at
        )
    except crud.AliasTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="That alias is already taken"
        ) from None
    await cache.forget(link.key)  # in case this code was remembered as "missing"
    LINKS_CREATED.inc()
    return schemas.LinkCreated(**schemas.LinkStats.from_link(link).model_dump(), secret_key=secret)


@api_router.get("/{key}", response_model=schemas.LinkStats, dependencies=[limit_manage])
async def get_link_stats(link: models.URL = Depends(get_owned_link)):
    # Saved clicks + clicks still waiting in Redis = the exact total, right now.
    total = link.clicks + await cache.pending_clicks(link.id)
    return schemas.LinkStats.from_link(link, clicks=total)


@api_router.patch("/{key}", response_model=schemas.LinkStats, dependencies=[limit_manage])
async def update_link(
    payload: schemas.LinkUpdate,
    link: models.URL = Depends(get_owned_link),
    db: AsyncSession = Depends(get_db_session),
):
    link = await crud.set_active(db, link, payload.is_active)
    await cache.forget(link.key)  # the cached copy is now out of date
    total = link.clicks + await cache.pending_clicks(link.id)
    return schemas.LinkStats.from_link(link, clicks=total)


@api_router.get("/{key}/clicks", response_model=schemas.ClickHistory, dependencies=[limit_manage])
async def get_click_history(
    days: int = Query(30, ge=1, le=366, description="How many days back"),
    link: models.URL = Depends(get_owned_link),
    db: AsyncSession = Depends(get_db_session),
):
    """Clicks per day (timezone.utc), newest first. Days without clicks are included as 0."""
    today = crud.utcnow().date()
    since = today - timedelta(days=days - 1)
    counts = await crud.daily_clicks(db, link.id, since)
    for day, pending in (await cache.pending_by_day(link.id)).items():
        if day >= since:
            counts[day] = counts.get(day, 0) + pending
    history = [
        schemas.DayClicks(
            day=today - timedelta(days=n), clicks=counts.get(today - timedelta(days=n), 0)
        )
        for n in range(days)
    ]
    return schemas.ClickHistory(key=link.key, days=history)


@api_router.get("/{key}/export", response_model=schemas.LinkExport, dependencies=[limit_manage])
async def export_link_data(
    link: models.URL = Depends(get_owned_link), db: AsyncSession = Depends(get_db_session)
):
    """Right of access: everything we store about this link, in one download."""
    counts = await crud.daily_clicks(db, link.id, since=datetime.min.date())
    for day, pending in (await cache.pending_by_day(link.id)).items():
        counts[day] = counts.get(day, 0) + pending
    total = link.clicks + await cache.pending_clicks(link.id)
    return schemas.LinkExport(
        link=schemas.LinkStats.from_link(link, clicks=total),
        daily_clicks=[schemas.DayClicks(day=d, clicks=c) for d, c in sorted(counts.items())],
    )


@api_router.delete("/{key}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[limit_manage])
async def delete_link(
    link: models.URL = Depends(get_owned_link), db: AsyncSession = Depends(get_db_session)
):
    """Right to be forgotten: the row is physically deleted, not just hidden.

    The database deletes its daily history with it (ON DELETE CASCADE), and we wipe
    every copy outside the database: the cached link and its pending clicks.
    """
    code, link_id = link.key, link.id
    await crud.delete_link(db, link)
    await cache.forget(code)
    await cache.drop_pending_clicks(link_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@legacy_router.post(
    "/create", response_model=schemas.LinkCreated, deprecated=True, dependencies=[limit_create]
)
async def create_link_legacy(
    payload: schemas.LinkCreate, db: AsyncSession = Depends(get_db_session)
):
    """Old endpoint. Use POST /api/links instead."""
    return await create_link(payload, db)


@redirect_router.get("/{short_key}", include_in_schema=False)
async def follow_link(short_key: str, db: AsyncSession = Depends(get_db_session)):
    # Bots constantly request things like /wp-login.php. Those can't be valid codes,
    # so we answer straight away instead of asking the database.
    if not keygen.KEY_PATTERN.fullmatch(short_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="URL not found")

    # 1. Ask Redis first. On a hit, the database is never touched (the session we were
    #    given doesn't even open a connection until its first query).
    found = await cache.get_link(short_key)
    REDIRECTS.labels("hit" if found else ("miss" if cache.enabled else "off")).inc()
    if found == MISSING:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="URL not found")

    # 2. Cache miss: ask the database, then remember the answer for next time.
    if found is None:
        link = await crud.get_link_by_key(db, short_key)
        if link is None:
            await cache.remember_missing(short_key)
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="URL not found")
        expires_at = crud.as_utc(link.expires_at)
        found = {
            "id": link.id,
            "target_url": link.target_url,
            "is_active": link.is_active,
            "expires_at": expires_at.isoformat() if expires_at else None,
        }
        await cache.remember_link(short_key, found)

    if not found["is_active"]:
        # 410 Gone: "this existed, but it was switched off on purpose".
        raise HTTPException(status.HTTP_410_GONE, detail="This link has been disabled")
    # Checked on every visit (not just when caching), so a cached link still expires
    # on time. .get(): entries cached before stage 10 have no expires_at.
    expires_at = found.get("expires_at")
    if expires_at and datetime.fromisoformat(expires_at) <= crud.utcnow():
        raise HTTPException(status.HTTP_410_GONE, detail="This link has expired")

    # 3. Count the click in Redis (saved to the database in batches by app/clicks.py).
    #    If Redis isn't available, count it directly in the database instead.
    if not await cache.add_click(found["id"], crud.utcnow().date()):
        await crud.record_click(db, found["id"])

    # 302 = "temporarily over there". We never use 301 ("moved forever"): browsers
    # remember a 301 and skip us next time, so clicks stop being counted and a
    # disabled link would keep working for anyone who visited it before.
    return RedirectResponse(url=found["target_url"], status_code=status.HTTP_302_FOUND)

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.cache import cache, connect_redis
from app.clicks import flush_clicks, flush_forever
from app.config import settings
from app.database import SessionLocal, engine
from app.routes import api_router, legacy_router, redirect_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # --- startup ---
    # Tables are created by migrations (alembic upgrade head), not here.
    cache.client = connect_redis()
    flusher = None
    if cache.enabled:
        flusher = asyncio.create_task(
            flush_forever(cache, SessionLocal, settings.click_flush_interval_seconds)
        )

    yield  # the app serves requests here

    # --- shutdown ---
    if flusher:
        flusher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await flusher
        await flush_clicks(cache, SessionLocal)  # save the last few clicks before exiting
        await cache.client.aclose()
        cache.client = None
    await engine.dispose()


app = FastAPI(
    title="URL Shortener",
    description="Short links with private, owner-only management.",
    version="0.4.0",
    lifespan=lifespan,
)


@app.get("/", tags=["status"])
async def root():
    return {"message": "URL Shortener is online.", "docs": "/docs"}


app.include_router(api_router)
app.include_router(legacy_router)
# The catch-all /{short_key} route must be added last, or it would capture /docs and friends.
app.include_router(redirect_router)

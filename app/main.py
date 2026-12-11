from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import engine
from app.routes import api_router, legacy_router, redirect_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Tables are created by migrations (alembic upgrade head), not here.
    yield
    # Runs once when the server stops: close every pooled database connection cleanly.
    await engine.dispose()


app = FastAPI(
    title="URL Shortener",
    description="Short links with private, owner-only management.",
    version="0.3.0",
    lifespan=lifespan,
)


@app.get("/", tags=["status"])
async def root():
    return {"message": "URL Shortener is online.", "docs": "/docs"}


app.include_router(api_router)
app.include_router(legacy_router)
# The catch-all /{short_key} route must be added last, or it would capture /docs and friends.
app.include_router(redirect_router)

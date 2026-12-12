"""The shapes of data going in and out of the API.

There are separate shapes on purpose: the secret key appears in exactly one of them
(LinkCreated), so it can only ever be shown once, right after the link is made.
"""

from datetime import datetime

from pydantic import BaseModel, Field, HttpUrl, field_validator

from app import models, url_safety
from app.config import settings


def short_url_for(key: str) -> str:
    return f"{settings.base_url.rstrip('/')}/{key}"


class LinkCreate(BaseModel):
    """What the client sends to create a link."""

    target_url: HttpUrl = Field(..., description="The long URL you want to shorten.")

    @field_validator("target_url")
    @classmethod
    def must_be_safe(cls, value: HttpUrl) -> HttpUrl:
        problem = url_safety.problem_with(value)
        if problem:
            raise ValueError(problem)  # FastAPI turns this into a 422 with the reason
        return value


class LinkUpdate(BaseModel):
    """What the owner can change."""

    is_active: bool


class LinkStats(BaseModel):
    """What the owner sees about their link. Never includes the secret."""

    key: str
    short_url: str
    target_url: str
    is_active: bool
    clicks: int
    created_at: datetime

    @classmethod
    def from_link(cls, link: models.URL, clicks: int | None = None) -> "LinkStats":
        return cls(
            key=link.key,
            short_url=short_url_for(link.key),
            target_url=link.target_url,
            is_active=link.is_active,
            clicks=link.clicks if clicks is None else clicks,
            created_at=link.created_at,
        )


class LinkCreated(LinkStats):
    """Returned once, when the link is created. Save the secret_key: we can't show it again."""

    secret_key: str = Field(
        ..., description="Send it as the X-Secret-Key header to manage this link."
    )

"""The shapes of data going in and out of the API.

There are separate shapes on purpose: the secret key appears in exactly one of them
(LinkCreated), so it can only ever be shown once, right after the link is made.
"""

from datetime import date, datetime

from pydantic import BaseModel, Field, HttpUrl, field_validator

from app import crud, keygen, models, url_safety
from app.config import settings


def short_url_for(key: str) -> str:
    return f"{settings.base_url.rstrip('/')}/{key}"


class LinkCreate(BaseModel):
    """What the client sends to create a link."""

    target_url: HttpUrl = Field(..., description="The long URL you want to shorten.")
    alias: str | None = Field(
        None,
        description="Optional custom code, e.g. 'my-cv'. 3-32 letters, digits, '-' or '_'.",
        examples=["my-cv"],
    )
    expires_in_days: int | None = Field(
        None, ge=1, le=3650, description="Optional: the link stops working after this many days."
    )

    @field_validator("target_url")
    @classmethod
    def must_be_safe(cls, value: HttpUrl) -> HttpUrl:
        problem = url_safety.problem_with(value)
        if problem:
            raise ValueError(problem)  # FastAPI turns this into a 422 with the reason
        return value

    @field_validator("alias")
    @classmethod
    def alias_must_be_usable(cls, value: str | None) -> str | None:
        if value is not None and not keygen.is_valid_key(value):
            raise ValueError(
                "Alias must be 3-32 letters, digits, '-' or '_', and not a reserved word"
            )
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
    expires_at: datetime | None = None

    @classmethod
    def from_link(cls, link: models.URL, clicks: int | None = None) -> "LinkStats":
        return cls(
            key=link.key,
            short_url=short_url_for(link.key),
            target_url=link.target_url,
            is_active=link.is_active,
            clicks=link.clicks if clicks is None else clicks,
            created_at=crud.as_utc(link.created_at),
            expires_at=crud.as_utc(link.expires_at),
        )


class LinkCreated(LinkStats):
    """Returned once, when the link is created. Save the secret_key: we can't show it again."""

    secret_key: str = Field(
        ..., description="Send it as the X-Secret-Key header to manage this link."
    )


class DayClicks(BaseModel):
    day: date
    clicks: int


class ClickHistory(BaseModel):
    key: str
    days: list[DayClicks]


class LinkExport(BaseModel):
    """Everything we store about a link (GDPR right of access)."""

    link: LinkStats
    daily_clicks: list[DayClicks]
    what_we_store: str = (
        "The target URL, the short code, a fingerprint of your secret key (not the key), "
        "whether the link is active, when it was created and expires, and click counts "
        "per day. We store no IP addresses, browser details or cookies about visitors."
    )

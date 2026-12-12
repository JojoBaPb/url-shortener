from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# SQLite only auto-numbers a primary key when its type is exactly INTEGER,
# so we use BIGINT on PostgreSQL and INTEGER on SQLite.
BigIntId = BigInteger().with_variant(Integer(), "sqlite")

MAX_URL_LENGTH = 2048
MAX_KEY_LENGTH = 32


class URL(Base):
    """One row per shortened link."""

    __tablename__ = "urls"

    id: Mapped[int] = mapped_column(BigIntId, primary_key=True)
    # public short code (random, or a custom alias); the unique index refuses duplicates
    key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH), unique=True, index=True)
    # fingerprint of the owner's secret key (see app/security.py); never the secret itself
    secret_hash: Mapped[str] = mapped_column(String(64))
    target_url: Mapped[str] = mapped_column(String(MAX_URL_LENGTH))
    # server_default: the DATABASE fills these in, even for rows inserted by other tools
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    clicks: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # empty = never expires
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LinkDailyClicks(Base):
    """How many clicks a link got on each day (timezone.utc). One row per link per day.

    We count clicks, nothing else: no IP addresses, no browsers, no cookies.
    ON DELETE CASCADE: deleting a link makes the DATABASE delete its history too,
    so nothing about a forgotten link can be left behind.
    """

    __tablename__ = "link_daily_clicks"

    link_id: Mapped[int] = mapped_column(
        BigIntId, ForeignKey("urls.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    clicks: Mapped[int] = mapped_column(Integer, server_default="0")

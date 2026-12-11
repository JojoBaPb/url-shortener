from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, func, true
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
    # public short code; the unique index makes the DATABASE refuse duplicates
    key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH), unique=True, index=True)
    # fingerprint of the owner's secret key (see app/security.py); never the secret itself
    secret_hash: Mapped[str] = mapped_column(String(64))
    target_url: Mapped[str] = mapped_column(String(MAX_URL_LENGTH))
    # server_default: the DATABASE fills these in, even for rows inserted by other tools
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    clicks: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

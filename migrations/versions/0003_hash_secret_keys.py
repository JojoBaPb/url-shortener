"""Store a fingerprint (HMAC-SHA256) of each secret key instead of the secret itself.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-13

Existing owners keep using the secret they already have: we fingerprint it here, and
the app fingerprints whatever they send and compares the two.

The SECRET_PEPPER setting must be the same here and in the running app.
"""

import hashlib
import hmac
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.config import settings

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fingerprint(secret: str) -> str:
    # Written out here instead of importing app.security, so this migration keeps
    # working even if that module changes in the future.
    return hmac.new(settings.secret_pepper.encode(), secret.encode(), hashlib.sha256).hexdigest()


def upgrade() -> None:
    op.add_column("urls", sa.Column("secret_hash", sa.String(64), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, secret_key FROM urls")).all()
    for row in rows:
        conn.execute(
            sa.text("UPDATE urls SET secret_hash = :h WHERE id = :id"),
            {"h": _fingerprint(row.secret_key), "id": row.id},
        )

    op.drop_index("ix_urls_secret_key", table_name="urls")
    with op.batch_alter_table("urls") as batch:
        batch.alter_column("secret_hash", existing_type=sa.String(64), nullable=False)
        batch.drop_column("secret_key")


def downgrade() -> None:
    # One-way door: the original secrets are gone for good (that's the point).
    # We put the fingerprint in the old column so the schema is valid again, but the
    # secrets owners hold will NOT work with the old code after a downgrade.
    op.add_column("urls", sa.Column("secret_key", sa.String(), nullable=True))
    op.execute("UPDATE urls SET secret_key = secret_hash")
    with op.batch_alter_table("urls") as batch:
        batch.alter_column("secret_key", existing_type=sa.String(), nullable=False)
        batch.drop_column("secret_hash")
    op.create_index("ix_urls_secret_key", "urls", ["secret_key"], unique=True)

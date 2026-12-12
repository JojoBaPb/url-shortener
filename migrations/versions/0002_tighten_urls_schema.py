"""Tighten the urls table: required columns, defaults, created_at, fewer useless indexes.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _recreate_mode() -> str:
    # SQLite can't add a column whose default is "now", so on SQLite we rebuild the
    # table (copy it to a new one). PostgreSQL can do everything in place.
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    # 1. Fill in any empty values left by the old code, so the NOT NULL rules below can't fail.
    op.execute("UPDATE urls SET is_active = TRUE WHERE is_active IS NULL")
    op.execute("UPDATE urls SET clicks = 0 WHERE clicks IS NULL")
    op.execute("DELETE FROM urls WHERE key IS NULL OR target_url IS NULL")

    # 2. The primary key already has an index, and nobody searches by target_url.
    #    Extra indexes only slow down every insert.
    op.drop_index("ix_urls_id", table_name="urls")
    op.drop_index("ix_urls_target_url", table_name="urls")

    with op.batch_alter_table("urls", recreate=_recreate_mode()) as batch:
        batch.alter_column("key", existing_type=sa.String(), type_=sa.String(32), nullable=False)
        batch.alter_column(
            "target_url", existing_type=sa.String(), type_=sa.String(2048), nullable=False
        )
        batch.alter_column(
            "is_active", existing_type=sa.Boolean(), nullable=False, server_default=sa.true()
        )
        batch.alter_column("clicks", existing_type=sa.Integer(), nullable=False, server_default="0")
        batch.add_column(
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("urls", recreate=_recreate_mode()) as batch:
        batch.drop_column("created_at")
        batch.alter_column("clicks", existing_type=sa.Integer(), nullable=True, server_default=None)
        batch.alter_column(
            "is_active", existing_type=sa.Boolean(), nullable=True, server_default=None
        )
        batch.alter_column(
            "target_url", existing_type=sa.String(2048), type_=sa.String(), nullable=True
        )
        batch.alter_column("key", existing_type=sa.String(32), type_=sa.String(), nullable=True)
    op.create_index("ix_urls_target_url", "urls", ["target_url"])
    op.create_index("ix_urls_id", "urls", ["id"])

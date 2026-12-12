"""Add link expiry and a per-day click history table.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A new column that may be empty can be added in place, even on SQLite.
    op.add_column("urls", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "link_daily_clicks",
        sa.Column(
            "link_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            sa.ForeignKey("urls.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("link_daily_clicks")
    with op.batch_alter_table("urls") as batch:
        batch.drop_column("expires_at")

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0149_left_creators"
down_revision: str | Sequence[str] | None = "0148_bot_nickname"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("left_creators", "left_pending")


def upgrade() -> None:
    have = sa.inspect(op.get_bind()).get_table_names()
    for table in _TABLES:
        if table in have:
            continue
        op.create_table(
            table,
            sa.Column("account_id", sa.String, primary_key=True),
            sa.Column("platform", sa.String, nullable=False),
            sa.Column("left_at", sa.DateTime, nullable=False),
            sa.Column("by_user_id", sa.String, nullable=True),
        )


def downgrade() -> None:
    have = sa.inspect(op.get_bind()).get_table_names()
    for table in _TABLES:
        if table in have:
            op.drop_table(table)

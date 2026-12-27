from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0207_messages_script_sales"
down_revision: str | Sequence[str] | None = "0206_messages_dir_created_fan"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_messages_script_sales"
_COLUMNS = ["account_id", "saved_reply_id", "direction", "is_unsent", "price_cents", "is_paid", "purchased_at",
            "fan_id", "message_id"]


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        where = sa.text("saved_reply_id IS NOT NULL")
        op.create_index(_INDEX, "messages", _COLUMNS, sqlite_where=where, postgresql_where=where, if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        where = sa.text("saved_reply_id IS NOT NULL")
        op.create_index("ix_messages_saved_reply", "messages", ["account_id", "saved_reply_id"],
                        sqlite_where=where, postgresql_where=where, if_not_exists=True)
        op.drop_index(_INDEX, "messages", if_exists=True)

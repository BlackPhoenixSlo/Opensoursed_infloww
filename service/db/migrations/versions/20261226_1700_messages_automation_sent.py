from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0210_messages_automation_sent"
down_revision: str | Sequence[str] | None = "0209_tx_uncleared"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_messages_automation_sent"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        where = sa.text("automation_kind IS NOT NULL")
        op.create_index(_INDEX, "messages",
                        ["account_id", "automation_kind", "created_at", "direction", "fan_id"],
                        sqlite_where=where, postgresql_where=where, if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        where = sa.text("automation_kind IS NOT NULL")
        op.create_index("ix_messages_automation_kind", "messages", ["account_id", "automation_kind", "created_at"],
                        sqlite_where=where, postgresql_where=where, if_not_exists=True)
        op.drop_index(_INDEX, "messages", if_exists=True)

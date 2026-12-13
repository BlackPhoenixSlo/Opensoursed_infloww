from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0169_ndb_chats_recent_index"
down_revision: str | Sequence[str] | None = "0168_ndb_tx_spend_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "chats"
_INDEX = "ix_chats_account_last_msg"
_OLD_INDEX = "ix_chats_last_msg"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    op.create_index(
        _INDEX,
        _TABLE,
        ["account_id", "last_message_at", "fan_id"],
        if_not_exists=True,
        sqlite_where=sa.text("hidden_locally = 0"),
        postgresql_where=sa.text("hidden_locally = FALSE"),
    )
    op.drop_index(_OLD_INDEX, _TABLE, if_exists=True)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    op.create_index(_OLD_INDEX, _TABLE, ["last_message_at"], if_not_exists=True)
    op.drop_index(_INDEX, _TABLE, if_exists=True)

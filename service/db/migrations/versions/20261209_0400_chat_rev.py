from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0159_chat_rev"
down_revision: str | Sequence[str] | None = "0158_fanvue_note_block"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE, _COLUMN = "chats", "rev"


def _live() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(_TABLE)} if _TABLE in inspector.get_table_names() else set()


def upgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names() and _COLUMN not in _live():
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    if _COLUMN in _live():
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COLUMN)

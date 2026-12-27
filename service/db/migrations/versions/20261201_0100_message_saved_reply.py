from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0146_message_saved_reply"
down_revision: str | Sequence[str] | None = "0145_account_purges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "messages"
_COL = "saved_reply_id"
_INDEX = "ix_messages_saved_reply"
_WHERE = "saved_reply_id IS NOT NULL"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _COL not in {c["name"] for c in insp.get_columns(_TABLE)}:
        op.add_column(_TABLE, sa.Column(_COL, sa.Integer(), nullable=True))
    if _INDEX not in {i["name"] for i in insp.get_indexes(_TABLE)}:
        op.create_index(_INDEX, _TABLE, ["account_id", _COL],
                        sqlite_where=sa.text(_WHERE), postgresql_where=sa.text(_WHERE))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    live = {i["name"] for i in insp.get_indexes(_TABLE)}
    for name in (_INDEX, "ix_messages_script_sales"):
        if name in live:
            op.drop_index(name, table_name=_TABLE)
    if _COL in {c["name"] for c in insp.get_columns(_TABLE)}:
        op.drop_column(_TABLE, _COL)

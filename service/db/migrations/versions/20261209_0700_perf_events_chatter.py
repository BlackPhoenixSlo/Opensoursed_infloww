from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0162_perf_events_chatter"
down_revision: str | Sequence[str] | None = "0161_request_failures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "perf_events"
_INDEX = "ix_perf_events_chatter"


def _cols() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        return
    if "chatter_id" not in _cols():
        op.add_column(_TABLE, sa.Column("chatter_id", sa.String, nullable=True))
    op.create_index(_INDEX, _TABLE, ["chatter_id"], if_not_exists=True)


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        return
    op.drop_index(_INDEX, _TABLE, if_exists=True)
    if "chatter_id" in _cols():
        with op.batch_alter_table(_TABLE) as b:
            b.drop_column("chatter_id")

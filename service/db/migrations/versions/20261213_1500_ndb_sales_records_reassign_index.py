from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0180_ndb_sales_records_reassign_index"
down_revision: str | Sequence[str] | None = "0178_ndb_messages_queue_unsent_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_actions_sales_reassign"
_WHERE = "action = 'sales.reassign' AND target_type = 'transaction'"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("actions"):
        op.create_index(
            _IX,
            "actions",
            ["account_id", "target_id", "id"],
            if_not_exists=True,
            sqlite_where=sa.text(_WHERE),
            postgresql_where=sa.text(_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("actions"):
        op.drop_index(_IX, "actions", if_exists=True)

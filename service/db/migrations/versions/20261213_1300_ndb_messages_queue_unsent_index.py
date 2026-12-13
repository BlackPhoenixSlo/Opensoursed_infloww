from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0178_ndb_messages_queue_unsent_index"
down_revision: str | Sequence[str] | None = "0177_ndb_retention_sweep_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_messages_queue_unsent"
_SQLITE_WHERE = (
    "mass_run_id IS NULL AND funnel_step IS NULL AND purchased_at IS NULL "
    "AND is_unsent IS 0 AND raw_json GLOB '*queueId*'"
)
_PG_WHERE = (
    "mass_run_id IS NULL AND funnel_step IS NULL AND purchased_at IS NULL "
    "AND is_unsent IS FALSE AND raw_json LIKE '%queueId%'"
)


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.create_index(
            _IX,
            "messages",
            ["account_id", "direction", "created_at"],
            if_not_exists=True,
            sqlite_where=sa.text(_SQLITE_WHERE),
            postgresql_where=sa.text(_PG_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.drop_index(_IX, "messages", if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0200_ndb_ai_replies_index"
down_revision: str | Sequence[str] | None = "0199_of_stats_daily_new_fans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_messages_full_ai_reply"
_SQLITE_WHERE = "automation_kind = 'full_ai_chat' AND direction = 'out' AND mass_run_id IS NULL AND is_unsent IS 0"
_PG_WHERE = "automation_kind = 'full_ai_chat' AND direction = 'out' AND mass_run_id IS NULL AND is_unsent IS FALSE"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.create_index(
            _IX,
            "messages",
            ["automation_kind", "created_at", "account_id", "fan_id", "direction", "mass_run_id", "is_unsent"],
            if_not_exists=True,
            sqlite_where=sa.text(_SQLITE_WHERE),
            postgresql_where=sa.text(_PG_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.drop_index(_IX, "messages", if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0170_ndb_inbox_lookup_indexes"
down_revision: str | Sequence[str] | None = "0169_ndb_chats_recent_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SKIP_IX = "ix_skip_list_account_reason"
_SNAP_SUB_IX = "ix_sub_snap_account_sub_at"
_SCRAPE_IX = "ix_scrape_history_deferred"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("skip_list"):
        op.create_index(_SKIP_IX, "skip_list", ["account_id", "reason", "fan_id"], if_not_exists=True)
    if insp.has_table("subscriber_snapshot"):
        op.create_index(
            _SNAP_SUB_IX,
            "subscriber_snapshot",
            ["account_id", "subscribe_at", "fan_id"],
            if_not_exists=True,
            sqlite_where=sa.text("subscribe_at IS NOT NULL"),
            postgresql_where=sa.text("subscribe_at IS NOT NULL"),
        )
    if insp.has_table("scrape_history"):
        op.create_index(
            _SCRAPE_IX,
            "scrape_history",
            ["account_id", "fan_id"],
            if_not_exists=True,
            sqlite_where=sa.text("history_deferred_at IS NOT NULL"),
            postgresql_where=sa.text("history_deferred_at IS NOT NULL"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("scrape_history"):
        op.drop_index(_SCRAPE_IX, "scrape_history", if_exists=True)
    if insp.has_table("subscriber_snapshot"):
        op.drop_index(_SNAP_SUB_IX, "subscriber_snapshot", if_exists=True)
    if insp.has_table("skip_list"):
        op.drop_index(_SKIP_IX, "skip_list", if_exists=True)

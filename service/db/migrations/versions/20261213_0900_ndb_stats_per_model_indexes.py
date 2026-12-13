from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0174_ndb_stats_per_model_indexes"
down_revision: str | Sequence[str] | None = "0173_ndb_fan_profiles_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FAN_SUB_IX = "ix_fans_sub_expires"
_FAN_SUB_WHERE = "subscription_expires_at IS NOT NULL"
_TX_STATS_IX = "ix_tx_acct_occ_stats"
_TX_STATS_WHERE = "fan_id IS NOT NULL"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fans"):
        op.create_index(
            _FAN_SUB_IX,
            "fans",
            ["account_id", "subscription_expires_at", "subscribed_at"],
            if_not_exists=True,
            sqlite_where=sa.text(_FAN_SUB_WHERE),
            postgresql_where=sa.text(_FAN_SUB_WHERE),
        )
    if insp.has_table("transactions"):
        op.create_index(
            _TX_STATS_IX,
            "transactions",
            ["account_id", "occurred_at", "status", "kind", "fan_id", "amount_cents"],
            if_not_exists=True,
            sqlite_where=sa.text(_TX_STATS_WHERE),
            postgresql_where=sa.text(_TX_STATS_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("transactions"):
        op.drop_index(_TX_STATS_IX, "transactions", if_exists=True)
    if insp.has_table("fans"):
        op.drop_index(_FAN_SUB_IX, "fans", if_exists=True)

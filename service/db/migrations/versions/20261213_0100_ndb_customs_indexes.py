from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0166_ndb_customs_indexes"
down_revision: str | Sequence[str] | None = "0165_request_failures_chatter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FANS_IX = "ix_fans_customs_owed"
_FANS_WHERE = "customs_owed_at IS NOT NULL"
_TX_IX = "ix_tx_kind_occ_cov"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fans"):
        op.create_index(
            _FANS_IX,
            "fans",
            ["account_id", "fan_id", "customs_owed_at"],
            if_not_exists=True,
            sqlite_where=sa.text(_FANS_WHERE),
            postgresql_where=sa.text(_FANS_WHERE),
        )
    if insp.has_table("transactions"):
        op.create_index(
            _TX_IX,
            "transactions",
            ["kind", "occurred_at", "account_id", "status", "fan_id", "amount_cents", "message_id"],
            if_not_exists=True,
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("transactions"):
        op.drop_index(_TX_IX, "transactions", if_exists=True)
    if insp.has_table("fans"):
        op.drop_index(_FANS_IX, "fans", if_exists=True)

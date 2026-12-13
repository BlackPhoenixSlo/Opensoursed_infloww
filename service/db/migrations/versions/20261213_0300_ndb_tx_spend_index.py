from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0168_ndb_tx_spend_index"
down_revision: str | Sequence[str] | None = "0167_ndb_followup_state_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "transactions"
_INDEX = "ix_tx_acct_occ_spend"
_WHERE = "fan_id IS NOT NULL AND amount_cents > 0"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    op.create_index(
        _INDEX,
        _TABLE,
        ["account_id", "occurred_at", "fan_id", "amount_cents", "currency", "status"],
        if_not_exists=True,
        sqlite_where=sa.text(_WHERE),
        postgresql_where=sa.text(_WHERE),
    )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    op.drop_index(_INDEX, _TABLE, if_exists=True)

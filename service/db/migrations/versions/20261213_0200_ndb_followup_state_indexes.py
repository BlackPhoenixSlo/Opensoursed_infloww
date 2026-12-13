from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0167_ndb_followup_state_indexes"
down_revision: str | Sequence[str] | None = "0166_ndb_customs_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "followup_state"
_MARKED_IX = "ix_followup_state_marked"
_MARKED_WHERE = "sending_at IS NOT NULL OR unconfirmed_at IS NOT NULL"
_COOLDOWN_IX = "ix_followup_state_cooldown"
_COOLDOWN_WHERE = "cooldown_until IS NOT NULL"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    cols = {c["name"] for c in insp.get_columns(_TABLE)}
    for col in ("sending_at", "unconfirmed_at"):
        if col not in cols:
            op.add_column(_TABLE, sa.Column(col, sa.DateTime(), nullable=True))
    op.create_index(
        _MARKED_IX,
        _TABLE,
        ["account_id", "sending_at", "fan_id"],
        if_not_exists=True,
        sqlite_where=sa.text(_MARKED_WHERE),
        postgresql_where=sa.text(_MARKED_WHERE),
    )
    op.create_index(
        _COOLDOWN_IX,
        _TABLE,
        ["account_id", "phase", "cooldown_until", "fan_id"],
        if_not_exists=True,
        sqlite_where=sa.text(_COOLDOWN_WHERE),
        postgresql_where=sa.text(_COOLDOWN_WHERE),
    )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        return
    op.drop_index(_COOLDOWN_IX, _TABLE, if_exists=True)
    op.drop_index(_MARKED_IX, _TABLE, if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0201_ndb_fans_spend_order_index"
down_revision: str | Sequence[str] | None = "0200_ndb_ai_replies_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_fans_acct_spend_fan"
_WHERE = "lifetime_spend_cents > 0"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fans"):
        op.create_index(
            _IX,
            "fans",
            ["account_id", sa.text("lifetime_spend_cents DESC"), "fan_id"],
            if_not_exists=True,
            sqlite_where=sa.text(_WHERE),
            postgresql_where=sa.text(_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fans"):
        op.drop_index(_IX, "fans", if_exists=True)

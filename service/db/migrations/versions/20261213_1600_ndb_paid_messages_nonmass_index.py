from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0181_ndb_paid_messages_nonmass_index"
down_revision: str | Sequence[str] | None = "0180_ndb_sales_records_reassign_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_messages_paid_out_created"
_WHERE = "direction = 'out' AND price_cents > 0"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.create_index(
            _IX,
            "messages",
            ["account_id", "created_at", "message_id"],
            if_not_exists=True,
            sqlite_where=sa.text(_WHERE),
            postgresql_where=sa.text(_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.drop_index(_IX, "messages", if_exists=True)

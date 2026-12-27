from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0209_tx_uncleared"
down_revision: str | Sequence[str] | None = "0208_vault_folder_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_tx_uncleared"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("transactions"):
        where = sa.text("status != 'cleared'")
        op.create_index(_INDEX, "transactions", ["status", "account_id", "occurred_at", "payout_pending_days"],
                        sqlite_where=where, postgresql_where=where, if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("transactions"):
        op.create_index("ix_tx_status_occurred", "transactions", ["status", "occurred_at"], if_not_exists=True)
        op.drop_index(_INDEX, "transactions", if_exists=True)

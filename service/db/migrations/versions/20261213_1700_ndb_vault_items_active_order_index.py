from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0182_ndb_vault_items_active_order_index"
down_revision: str | Sequence[str] | None = "0181_ndb_paid_messages_nonmass_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_vault_acct_active_created"
_WHERE = "removed_at IS NULL"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("vault_items"):
        op.create_index(
            _IX,
            "vault_items",
            ["account_id", "created_at", "media_id"],
            if_not_exists=True,
            sqlite_where=sa.text(_WHERE),
            postgresql_where=sa.text(_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("vault_items"):
        op.drop_index(_IX, "vault_items", if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0171_ndb_vault_media_stats_indexes"
down_revision: str | Sequence[str] | None = "0170_ndb_inbox_lookup_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MSG_IX = "ix_messages_mass_msg"
_MSG_WHERE = "mass_run_id IS NOT NULL"
_VS_IX = "ix_vault_sends_stats"
_VS_OLD_IX = "ix_vault_sends_media"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.create_index(
            _MSG_IX,
            "messages",
            ["account_id", "fan_id", "message_id"],
            unique=True,
            if_not_exists=True,
            sqlite_where=sa.text(_MSG_WHERE),
            postgresql_where=sa.text(_MSG_WHERE),
        )
    if insp.has_table("vault_sends"):
        op.create_index(
            _VS_IX,
            "vault_sends",
            ["account_id", "media_id", "sent_at", "fan_id", "price_cents", "was_purchased", "message_id"],
            if_not_exists=True,
        )
        op.drop_index(_VS_OLD_IX, "vault_sends", if_exists=True)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("vault_sends"):
        op.create_index(_VS_OLD_IX, "vault_sends", ["account_id", "media_id", "sent_at"], if_not_exists=True)
        op.drop_index(_VS_IX, "vault_sends", if_exists=True)
    if insp.has_table("messages"):
        op.drop_index(_MSG_IX, "messages", if_exists=True)

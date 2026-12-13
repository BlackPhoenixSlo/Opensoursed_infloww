from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0176_ndb_notif_and_bot_indexes"
down_revision: str | Sequence[str] | None = "0175_ndb_paid_messages_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UNREAD_IX = "ix_agency_notifications_unread"
_UNREAD_WHERE = "read_at IS NULL"
_KIND_IX = "ix_agency_notifications_agency_kind"
_BOT_IX = "ix_fans_is_bot"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("agency_notifications"):
        op.create_index(
            _UNREAD_IX,
            "agency_notifications",
            ["agency_user_id", "kind"],
            if_not_exists=True,
            sqlite_where=sa.text(_UNREAD_WHERE),
            postgresql_where=sa.text(_UNREAD_WHERE),
        )
        op.create_index(
            _KIND_IX,
            "agency_notifications",
            ["agency_user_id", "kind", "account_id"],
            if_not_exists=True,
        )
    if insp.has_table("fans"):
        op.create_index(
            _BOT_IX,
            "fans",
            ["account_id", "fan_id"],
            if_not_exists=True,
            sqlite_where=sa.text("is_bot IS 1"),
            postgresql_where=sa.text("is_bot IS TRUE"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fans"):
        op.drop_index(_BOT_IX, "fans", if_exists=True)
    if insp.has_table("agency_notifications"):
        op.drop_index(_KIND_IX, "agency_notifications", if_exists=True)
        op.drop_index(_UNREAD_IX, "agency_notifications", if_exists=True)

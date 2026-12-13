from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0175_ndb_paid_messages_indexes"
down_revision: str | Sequence[str] | None = "0174_ndb_stats_per_model_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MASS_CREATED_IX = "ix_messages_mass_created"
_MASS_CREATED_WHERE = "mass_run_id IS NOT NULL"
_MASS_PAID_IX = "ix_messages_mass_paid"
_MASS_PAID_SQLITE = (
    "mass_run_id IS NOT NULL AND (is_paid IS 1 OR purchased_at IS NOT NULL) "
    "AND funnel_step IS NULL"
)
_MASS_PAID_PG = (
    "mass_run_id IS NOT NULL AND (is_paid IS TRUE OR purchased_at IS NOT NULL) "
    "AND funnel_step IS NULL"
)
_QUEUE_PAID_IX = "ix_messages_queue_paid"
_QUEUE_PAID_SQLITE = (
    "mass_run_id IS NULL AND (is_paid IS 1 OR purchased_at IS NOT NULL) "
    "AND funnel_step IS NULL AND raw_json GLOB '*queueId*'"
)
_QUEUE_PAID_PG = (
    "mass_run_id IS NULL AND (is_paid IS TRUE OR purchased_at IS NOT NULL) "
    "AND funnel_step IS NULL AND raw_json LIKE '%queueId%'"
)


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.create_index(
            _MASS_CREATED_IX,
            "messages",
            ["account_id", "direction", "created_at", "mass_run_id", "price_cents"],
            if_not_exists=True,
            sqlite_where=sa.text(_MASS_CREATED_WHERE),
            postgresql_where=sa.text(_MASS_CREATED_WHERE),
        )
        op.create_index(
            _MASS_PAID_IX,
            "messages",
            ["mass_run_id", "account_id", "direction", "created_at", "fan_id", "message_id", "price_cents"],
            if_not_exists=True,
            sqlite_where=sa.text(_MASS_PAID_SQLITE),
            postgresql_where=sa.text(_MASS_PAID_PG),
        )
        op.create_index(
            _QUEUE_PAID_IX,
            "messages",
            ["account_id", "direction", "created_at", "fan_id", "message_id", "price_cents"],
            if_not_exists=True,
            sqlite_where=sa.text(_QUEUE_PAID_SQLITE),
            postgresql_where=sa.text(_QUEUE_PAID_PG),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("messages"):
        op.drop_index(_QUEUE_PAID_IX, "messages", if_exists=True)
        op.drop_index(_MASS_PAID_IX, "messages", if_exists=True)
        op.drop_index(_MASS_CREATED_IX, "messages", if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0173_ndb_fan_profiles_indexes"
down_revision: str | Sequence[str] | None = "0172_ndb_funnel_state_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPLIED_IX = "ix_fan_profiles_account_applied"
_PENDING_IX = "ix_fan_profiles_pending_reapply"
_PENDING_WHERE = (
    "last_applied_at IS NULL OR last_applied_nickname IS NULL "
    "OR last_applied_notes IS NULL OR last_generated_at > last_applied_at"
)


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fan_profiles"):
        op.create_index(
            _APPLIED_IX,
            "fan_profiles",
            ["account_id", "last_applied_at", "fan_id"],
            if_not_exists=True,
        )
        op.create_index(
            _PENDING_IX,
            "fan_profiles",
            ["account_id", "last_applied_at", "fan_id"],
            if_not_exists=True,
            sqlite_where=sa.text(_PENDING_WHERE),
            postgresql_where=sa.text(_PENDING_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("fan_profiles"):
        op.drop_index(_PENDING_IX, "fan_profiles", if_exists=True)
        op.drop_index(_APPLIED_IX, "fan_profiles", if_exists=True)

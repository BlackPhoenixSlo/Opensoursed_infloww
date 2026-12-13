from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0172_ndb_funnel_state_indexes"
down_revision: str | Sequence[str] | None = "0171_ndb_vault_media_stats_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MR_IX = "ix_mass_runs_account_funnel"
_MR_WHERE = "funnel_id IS NOT NULL"
_FS_STATUS_IX = "ix_funnel_state_run_status"
_FS_MARKED_IX = "ix_funnel_state_marked"
_FS_MARKED_WHERE = "sending_at IS NOT NULL OR unconfirmed_at IS NOT NULL"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("mass_runs"):
        op.create_index(
            _MR_IX,
            "mass_runs",
            ["account_id", "status", "id"],
            if_not_exists=True,
            sqlite_where=sa.text(_MR_WHERE),
            postgresql_where=sa.text(_MR_WHERE),
        )
    if insp.has_table("funnel_state"):
        op.create_index(
            _FS_STATUS_IX,
            "funnel_state",
            ["mass_run_id", "status", "fan_id"],
            if_not_exists=True,
        )
        op.create_index(
            _FS_MARKED_IX,
            "funnel_state",
            ["sending_at", "fan_id", "mass_run_id"],
            if_not_exists=True,
            sqlite_where=sa.text(_FS_MARKED_WHERE),
            postgresql_where=sa.text(_FS_MARKED_WHERE),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("funnel_state"):
        op.drop_index(_FS_MARKED_IX, "funnel_state", if_exists=True)
        op.drop_index(_FS_STATUS_IX, "funnel_state", if_exists=True)
    if insp.has_table("mass_runs"):
        op.drop_index(_MR_IX, "mass_runs", if_exists=True)

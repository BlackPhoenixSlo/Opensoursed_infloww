from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0185_ndb_funnel_state_fan_index"
down_revision: str | Sequence[str] | None = "0184_ndb_audit_retention_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FS_IX = "ix_funnel_state_fan"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("funnel_state"):
        op.create_index(
            _FS_IX,
            "funnel_state",
            ["fan_id"],
            if_not_exists=True,
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("funnel_state"):
        op.drop_index(_FS_IX, "funnel_state", if_exists=True)

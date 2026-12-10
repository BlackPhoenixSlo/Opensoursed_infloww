from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0163_relay_events"
down_revision: str | Sequence[str] | None = "0162_perf_events_chatter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "relay_events"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("at", sa.DateTime, nullable=False),
            sa.Column("kind", sa.String(8), nullable=False),
            sa.Column("deadline_at", sa.DateTime, nullable=True),
            sa.CheckConstraint("kind IN ('notice','stop','boot')", name="ck_relay_events_kind"),
        )
    op.create_index("ix_relay_events_at", _TABLE, ["at"], if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

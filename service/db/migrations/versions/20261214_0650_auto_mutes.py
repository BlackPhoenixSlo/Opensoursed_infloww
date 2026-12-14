from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0192_auto_mutes"
down_revision: str | Sequence[str] | None = "0191_manual_ppv_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "auto_mutes"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("account_id", sa.String, primary_key=True),
            sa.Column("fan_id", sa.BigInteger, primary_key=True),
            sa.Column("muted_at", sa.DateTime, nullable=False),
            sa.Column("sent", sa.Integer, nullable=False),
            sa.Column("bought", sa.Integer, nullable=False),
            sa.Column("state", sa.String, nullable=False),
            sa.Column("strikes", sa.Integer, nullable=False, server_default=sa.text("0")),
            sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
            sa.Column("changed_at", sa.DateTime, nullable=False),
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

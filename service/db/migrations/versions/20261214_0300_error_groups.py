from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0188_error_groups"
down_revision: str | Sequence[str] | None = "0187_fan_reply_controls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "error_groups"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("fingerprint", sa.String(16), nullable=False),
            sa.Column("source", sa.String(8), nullable=False),
            sa.Column("kind", sa.String(64), nullable=False),
            sa.Column("frame", sa.String(200), nullable=True),
            sa.Column("message", sa.String(300), nullable=False),
            sa.Column("sample", sa.Text, nullable=True),
            sa.Column("count", sa.Integer, nullable=False),
            sa.Column("first_seen", sa.DateTime, nullable=False),
            sa.Column("last_seen", sa.DateTime, nullable=False),
        )
    op.create_index("ux_error_groups_fingerprint", _TABLE, ["fingerprint"], unique=True, if_not_exists=True)
    op.create_index("ix_error_groups_last_seen", _TABLE, ["last_seen"], if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

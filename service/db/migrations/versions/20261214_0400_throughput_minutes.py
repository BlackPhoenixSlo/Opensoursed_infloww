from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0189_throughput_minutes"
down_revision: str | Sequence[str] | None = "0188_error_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "throughput_minutes"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("minute", sa.DateTime, nullable=False),
            sa.Column("kind", sa.String(3), nullable=False),
            sa.Column("grp", sa.String(120), nullable=False),
            sa.Column("n", sa.Integer, nullable=False),
            sa.Column("n4xx", sa.Integer, nullable=False),
            sa.Column("n5xx", sa.Integer, nullable=False),
            sa.Column("n403", sa.Integer, nullable=False),
            sa.Column("n429", sa.Integer, nullable=False),
            sa.Column("hist", sa.Text, nullable=True),
        )
    op.create_index("ix_throughput_minutes_minute", _TABLE, ["minute"], if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

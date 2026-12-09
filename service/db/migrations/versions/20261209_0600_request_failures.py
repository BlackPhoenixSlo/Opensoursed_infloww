from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0161_request_failures"
down_revision: str | Sequence[str] | None = "0160_fanvue_webhook_unapplied"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "request_failures"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("first_at", sa.DateTime, nullable=False),
            sa.Column("last_at", sa.DateTime, nullable=False),
            sa.Column("employee_id", sa.Integer, nullable=True),
            sa.Column("account_id", sa.String(64), nullable=True),
            sa.Column("method", sa.String(8), nullable=False),
            sa.Column("path", sa.String(200), nullable=False),
            sa.Column("status", sa.Integer, nullable=False),
            sa.Column("count", sa.Integer, nullable=False),
            sa.Column("detail", sa.String(300), nullable=True),
        )
    op.create_index("ix_request_failures_last_at", _TABLE, ["last_at"], if_not_exists=True)
    op.create_index("ix_request_failures_account_last", _TABLE, ["account_id", "last_at"], if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

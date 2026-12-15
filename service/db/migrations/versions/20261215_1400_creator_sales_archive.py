from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0193_creator_sales_archive"
down_revision: str | Sequence[str] | None = "0192_auto_mutes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "creator_sales_archive"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("account_id", sa.String, primary_key=True),
            sa.Column("left_at", sa.DateTime, primary_key=True),
            sa.Column("platform", sa.String, nullable=False),
            sa.Column("agency_user_id", sa.String),
            sa.Column("name", sa.String),
            sa.Column("tx_count", sa.Integer, nullable=False),
            sa.Column("gross_cents", sa.Integer, nullable=False),
            sa.Column("net_cents", sa.Integer, nullable=False),
            sa.Column("summary_json", sa.Text, nullable=False),
            sa.Column("csv_gz", sa.LargeBinary, nullable=False),
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

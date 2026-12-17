from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0198_model_card_snapshot"
down_revision: str | Sequence[str] | None = "0197_login_sessions_drop_ip"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "model_card_snapshot"


def upgrade() -> None:
    if _TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("profile_json", sa.Text(), nullable=True),
        sa.Column("profile_at", sa.DateTime(), nullable=True),
        sa.Column("active_fans", sa.Integer(), nullable=True),
        sa.Column("active_at", sa.DateTime(), nullable=True),
        sa.Column("today_day", sa.String(), nullable=True),
        sa.Column("today_new_fans", sa.Integer(), nullable=True),
        sa.Column("today_at", sa.DateTime(), nullable=True),
        sa.Column("attempted_at", sa.DateTime(), nullable=True),
        sa.Column("retry_after", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"],
            name="fk_model_card_snapshot_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", name="pk_model_card_snapshot"),
    )


def downgrade() -> None:
    if _TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(_TABLE)

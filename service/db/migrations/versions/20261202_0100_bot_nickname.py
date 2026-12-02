from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0148_bot_nickname"
down_revision: str | Sequence[str] | None = "0146_message_saved_reply"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLS = (("fans", "nickname_for_bot"), ("account_ai_config", "default_fan_name"))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, col in _COLS:
        if col not in {c["name"] for c in insp.get_columns(table)}:
            op.add_column(table, sa.Column(col, sa.String(), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, col in _COLS:
        if col in {c["name"] for c in insp.get_columns(table)}:
            op.drop_column(table, col)

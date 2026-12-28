from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0211_bought_checked_at"
down_revision: str | Sequence[str] | None = "0210_messages_automation_sent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "fan_media_syncs"
_COL = "bought_checked_at"


def _has_col(insp) -> bool:
    return insp.has_table(_TABLE) and any(c["name"] == _COL for c in insp.get_columns(_TABLE))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_TABLE) and not _has_col(insp):
        op.add_column(_TABLE, sa.Column(_COL, sa.DateTime(), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _has_col(insp):
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COL)

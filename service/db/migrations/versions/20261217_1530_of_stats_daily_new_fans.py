from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0199_of_stats_daily_new_fans"
down_revision: str | Sequence[str] | None = "0198_model_card_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "of_stats_daily"
_COL = "new_fans"


def _has_col(insp) -> bool:
    return insp.has_table(_TABLE) and any(c["name"] == _COL for c in insp.get_columns(_TABLE))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_TABLE) and not _has_col(insp):
        op.add_column(_TABLE, sa.Column(_COL, sa.Integer(), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _has_col(insp):
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COL)

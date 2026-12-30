from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0212_chat_has_tipped"
down_revision: str | Sequence[str] | None = "0211_bought_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "chats"
_COL = "has_tipped"


def _has_col(insp) -> bool:
    return insp.has_table(_TABLE) and any(c["name"] == _COL for c in insp.get_columns(_TABLE))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_TABLE) and not _has_col(insp):
        op.add_column(_TABLE, sa.Column(_COL, sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    if _has_col(sa.inspect(op.get_bind())):
        op.drop_column(_TABLE, _COL)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0158_fanvue_note_block"
down_revision: str | Sequence[str] | None = "0157_fanvue_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE, _COLUMN = "fanvue_ids", "note_block"


def _live() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(_TABLE)} if _TABLE in inspector.get_table_names() else set()


def upgrade() -> None:
    if _COLUMN not in _live():
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    if _COLUMN in _live():
        op.drop_column(_TABLE, _COLUMN)

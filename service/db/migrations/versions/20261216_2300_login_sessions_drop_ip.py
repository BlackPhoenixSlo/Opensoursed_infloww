from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0197_login_sessions_drop_ip"
down_revision: str | Sequence[str] | None = "0196_login_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "login_sessions"
_COL = "ip"


def _has_column(insp) -> bool:
    return insp.has_table(_TABLE) and any(c["name"] == _COL for c in insp.get_columns(_TABLE))


def upgrade() -> None:
    if _has_column(sa.inspect(op.get_bind())):
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COL)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_TABLE) and not _has_column(insp):
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column(_COL, sa.String, nullable=True))

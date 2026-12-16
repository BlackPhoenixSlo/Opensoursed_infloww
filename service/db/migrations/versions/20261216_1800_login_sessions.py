from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0196_login_sessions"
down_revision: str | Sequence[str] | None = "0195_funnel_user_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "login_sessions"
_INDEX = "uq_login_sessions_principal_issued"
_ACTORS = ("users", "chatters")
_COL = "actors_valid_after"


def _has_column(insp, table: str) -> bool:
    return insp.has_table(table) and any(c["name"] == _COL for c in insp.get_columns(table))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("sid", sa.String, primary_key=True),
            sa.Column("kind", sa.String(8), nullable=False),
            sa.Column("principal_id", sa.String, nullable=False),
            sa.Column("issued_ms", sa.BigInteger, nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("last_seen_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("ip", sa.String),
            sa.Column("country", sa.String),
            sa.Column("user_agent", sa.String(512)),
            sa.Column("revoked_at", sa.DateTime),
        )
        op.create_index(_INDEX, _TABLE, ["kind", "principal_id", "issued_ms"], unique=True)
    for table in _ACTORS:
        if insp.has_table(table) and not _has_column(insp, table):
            with op.batch_alter_table(table) as batch:
                batch.add_column(sa.Column(_COL, sa.DateTime, nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table in _ACTORS:
        if _has_column(insp, table):
            with op.batch_alter_table(table) as batch:
                batch.drop_column(_COL)
    if insp.has_table(_TABLE):
        op.drop_table(_TABLE)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0195_funnel_user_id"
down_revision: str | Sequence[str] | None = "0194_grok_house_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "mass_message_funnels"
_COL = "user_id"
_IDX = "ix_mass_message_funnels_user_id"
_UQ_USER_NAME = "uq_mass_message_funnels_user_name"
_UQ_GLOBAL_NAME = "uq_mass_message_funnels_global_name"

_BACKFILL_SQL = (
    "UPDATE OR IGNORE mass_message_funnels SET user_id = ("
    "SELECT MIN(ua.user_id) FROM user_accounts ua JOIN users u ON u.id = ua.user_id "
    "WHERE NOT u.is_admin AND ua.account_id IN ("
    "SELECT mr.account_id FROM mass_runs mr WHERE mr.funnel_id = mass_message_funnels.id "
    "UNION SELECT fm.account_id FROM funnel_account_media fm WHERE fm.funnel_id = mass_message_funnels.id"
    ") HAVING COUNT(DISTINCT ua.user_id) = 1"
    ") WHERE user_id IS NULL"
)


def backfill(conn) -> int:
    return conn.execute(sa.text(_BACKFILL_SQL)).rowcount or 0


def _has_global_name_unique(insp) -> bool:
    for uc in insp.get_unique_constraints(_TABLE):
        if list(uc.get("column_names") or []) == ["name"]:
            return True
    for ix in insp.get_indexes(_TABLE):
        if ix.get("unique") and list(ix.get("column_names") or []) == ["name"] and ix.get("name") != _UQ_GLOBAL_NAME:
            return True
    return False


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(_TABLE):
        return
    cols = {c["name"] for c in insp.get_columns(_TABLE)}
    if _COL not in cols:
        op.add_column(_TABLE, sa.Column(_COL, sa.String, nullable=True))
    op.create_index(_IDX, _TABLE, [_COL], if_not_exists=True)
    if insp.has_table("user_accounts"):
        backfill(bind)
    insp = sa.inspect(bind)
    if _has_global_name_unique(insp):
        with op.batch_alter_table(_TABLE, recreate="always") as batch_op:
            batch_op.create_unique_constraint(_UQ_USER_NAME, [_COL, "name"])
    else:
        uqs = {tuple(uc.get("column_names") or ()) for uc in insp.get_unique_constraints(_TABLE)}
        if (_COL, "name") not in uqs:
            with op.batch_alter_table(_TABLE) as batch_op:
                batch_op.create_unique_constraint(_UQ_USER_NAME, [_COL, "name"])
    op.create_index(
        _UQ_GLOBAL_NAME,
        _TABLE,
        ["name"],
        unique=True,
        if_not_exists=True,
        sqlite_where=sa.text("user_id IS NULL"),
        postgresql_where=sa.text("user_id IS NULL"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(_TABLE):
        return
    op.drop_index(_UQ_GLOBAL_NAME, _TABLE, if_exists=True)
    op.drop_index(_IDX, _TABLE, if_exists=True)
    cols = {c["name"] for c in insp.get_columns(_TABLE)}
    if _COL in cols:
        with op.batch_alter_table(_TABLE, recreate="always") as batch_op:
            batch_op.drop_column(_COL)

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from alembic.util import CommandError

revision: str = "0190_vault_hide_standard_folders"
down_revision: str | Sequence[str] | None = "0189_throughput_minutes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Twin added the same column as 0125_vault_folder_visibility; the guard makes this a no-op there.
_TABLE = "vault_account_settings"
_COL = "hide_standard_folders"
_TWIN_REV = "0125_vault_folder_visibility"


def _cols() -> set[str]:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(_TABLE)}


def upgrade() -> None:
    cols = _cols()
    if cols and _COL not in cols:
        op.add_column(_TABLE, sa.Column(_COL, sa.Boolean(), nullable=False, server_default=sa.false()))


def _twin_owns() -> bool:
    try:
        return context.script.get_revision(_TWIN_REV) is not None
    except CommandError:
        return False


def downgrade() -> None:
    if _COL in _cols() and not _twin_owns():
        with op.batch_alter_table(_TABLE) as b:
            b.drop_column(_COL)

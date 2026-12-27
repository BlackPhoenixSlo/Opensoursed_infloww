from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0208_vault_folder_counts"
down_revision: str | Sequence[str] | None = "0207_messages_script_sales"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_vault_folder_counts"
_STATES = "CAST(json_extract(CASE WHEN json_valid(raw_json) THEN raw_json END, '$.listStates') AS TEXT)"


def _applies() -> bool:
    bind = op.get_bind()
    return bind.dialect.name == "sqlite" and sa.inspect(bind).has_table("vault_items")


def upgrade() -> None:
    if _applies():
        op.create_index(_INDEX, "vault_items",
                        ["account_id", "of_folder_ids", sa.text(_STATES), "kind", "created_at"],
                        sqlite_where=sa.text("removed_at IS NULL"), if_not_exists=True)


def downgrade() -> None:
    if _applies():
        op.drop_index(_INDEX, "vault_items", if_exists=True)

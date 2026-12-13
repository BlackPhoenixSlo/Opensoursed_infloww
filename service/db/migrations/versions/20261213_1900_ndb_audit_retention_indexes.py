from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0184_ndb_audit_retention_indexes"
down_revision: str | Sequence[str] | None = "0182_ndb_vault_items_active_order_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES: tuple[tuple[str, str, list[str], str | None], ...] = (
    ("ai_decisions", "ix_ai_decisions_parent", ["parent_id"], "parent_id IS NOT NULL"),
    ("ai_decisions", "ix_ai_decisions_test_created", ["created_at"], "mode = 'test'"),
    ("fanvue_webhook_events", "ix_fanvue_webhook_applied", ["applied_at"], "applied_at IS NOT NULL"),
)


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, name, cols, where in _INDEXES:
        if not insp.has_table(table):
            continue
        existing_cols = {c["name"] for c in insp.get_columns(table)}
        if not set(cols).issubset(existing_cols):
            continue
        kw = {"if_not_exists": True}
        if where is not None:
            kw["sqlite_where"] = sa.text(where)
            kw["postgresql_where"] = sa.text(where)
        op.create_index(name, table, cols, **kw)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, name, _cols, _where in reversed(_INDEXES):
        if insp.has_table(table):
            op.drop_index(name, table, if_exists=True)

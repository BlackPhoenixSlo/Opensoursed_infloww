from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0157_fanvue_ids"
down_revision: str | Sequence[str] | None = "0156_employee_deleted_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDS, _EVENTS = "fanvue_ids", "fanvue_webhook_events"


def upgrade() -> None:
    live = set(sa.inspect(op.get_bind()).get_table_names())
    if _IDS not in live:
        op.create_table(
            _IDS,
            sa.Column("account_id", sa.Text, nullable=False),
            sa.Column("kind", sa.Text, nullable=False),
            sa.Column("uuid", sa.Text, nullable=False),
            sa.Column("alias", sa.BigInteger, nullable=False),
            sa.Column("tombstoned_at", sa.DateTime, nullable=True),
            sa.UniqueConstraint("account_id", "kind", "uuid", name="uq_fanvue_ids_uuid"),
            sa.UniqueConstraint("account_id", "kind", "alias", name="uq_fanvue_ids_kind_alias"),
            sa.UniqueConstraint("account_id", "alias", name="uq_fanvue_ids_alias"),
        )
    if _EVENTS not in live:
        op.create_table(
            _EVENTS,
            sa.Column("event_id", sa.Text, primary_key=True),
            sa.Column("account_id", sa.Text, nullable=False),
            sa.Column("type", sa.Text, nullable=False),
            sa.Column("raw", sa.LargeBinary, nullable=False),
            sa.Column("received_at", sa.DateTime, nullable=False),
            sa.Column("applied_at", sa.DateTime, nullable=True),
        )


def downgrade() -> None:
    live = set(sa.inspect(op.get_bind()).get_table_names())
    for table in (_EVENTS, _IDS):
        if table in live:
            op.drop_table(table)

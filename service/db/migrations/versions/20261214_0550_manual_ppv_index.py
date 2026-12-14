from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_manual_ppv_index"
down_revision: str | Sequence[str] | None = "0191_training_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WHERE = ("direction = 'out' AND price_cents > 0 AND mass_run_id IS NULL AND automation_kind IS NULL "
          "AND funnel_step IS NULL AND is_unsent IS FALSE")
_QUEUE_WHERE = "direction = 'out' AND price_cents > 0 AND raw_json {} '{}'"
_QID = {
    "sqlite": "CAST(json_extract(CASE WHEN json_valid(raw_json) THEN raw_json END, '$.queueId') AS TEXT)",
    "postgresql": "(CASE WHEN raw_json IS JSON OBJECT THEN CAST(raw_json AS JSONB) ->> 'queueId' END)",
}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("messages"):
        return
    op.create_index("ix_messages_manual_ppv", "messages",
                    ["account_id", "fan_id", "price_cents", "is_paid", "purchased_at", "sent_by_employee_id",
                     "message_id", "direction", "is_unsent", "mass_run_id", "automation_kind", "funnel_step"],
                    if_not_exists=True, sqlite_where=sa.text(_WHERE), postgresql_where=sa.text(_WHERE))
    op.create_index("ix_messages_ppv_queue_id", "messages",
                    ["account_id", sa.text(_QID.get(bind.dialect.name, _QID["sqlite"])), "fan_id"],
                    if_not_exists=True, sqlite_where=sa.text(_QUEUE_WHERE.format("GLOB", "*queueId*")),
                    postgresql_where=sa.text(_QUEUE_WHERE.format("LIKE", "%queueId%")))


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        for name in ("ix_messages_ppv_queue_id", "ix_messages_manual_ppv"):
            op.drop_index(name, "messages", if_exists=True)

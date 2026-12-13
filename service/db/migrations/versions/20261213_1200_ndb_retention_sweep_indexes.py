from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0177_ndb_retention_sweep_indexes"
down_revision: str | Sequence[str] | None = "0176_ndb_notif_and_bot_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JOBS_IX = "ix_jobs_status_created"
_EVENT_IX = "ix_event_inbox_received"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("scheduled_jobs"):
        op.create_index(
            _JOBS_IX,
            "scheduled_jobs",
            ["status", "created_at"],
            if_not_exists=True,
        )
    if insp.has_table("event_inbox"):
        op.create_index(
            _EVENT_IX,
            "event_inbox",
            ["received_at", "event_type", "provider_event_id"],
            if_not_exists=True,
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("event_inbox"):
        op.drop_index(_EVENT_IX, "event_inbox", if_exists=True)
    if insp.has_table("scheduled_jobs"):
        op.drop_index(_JOBS_IX, "scheduled_jobs", if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0160_fanvue_webhook_unapplied"
down_revision: str | Sequence[str] | None = "0159_chat_rev"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE, _INDEX, _WHERE = "fanvue_webhook_events", "ix_fanvue_webhook_unapplied", "applied_at IS NULL"


def upgrade() -> None:
    op.create_index(_INDEX, _TABLE, ["account_id", "received_at"], if_not_exists=True,
                    sqlite_where=sa.text(_WHERE), postgresql_where=sa.text(_WHERE))


def downgrade() -> None:
    op.drop_index(_INDEX, _TABLE, if_exists=True)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0206_messages_dir_created_fan"
down_revision: str | Sequence[str] | None = "0205_fan_is_performer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_messages_dir_created_fan"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        op.create_index(_INDEX, "messages", ["account_id", "direction", "created_at", "fan_id"], if_not_exists=True)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("messages"):
        op.create_index("ix_messages_dir_created", "messages", ["account_id", "direction", "created_at"], if_not_exists=True)
        op.drop_index(_INDEX, "messages", if_exists=True)

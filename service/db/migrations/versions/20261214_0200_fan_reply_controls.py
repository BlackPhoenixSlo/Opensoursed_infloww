from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0187_fan_reply_controls"
down_revision: str | Sequence[str] | None = "0186_owner_token_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
TWIN_REVISION = "0126_fan_reply_control"


# has_table guard: Twin creates the same table under its own revision; merging either way stays a no-op.
def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("fan_reply_controls"):
        return
    op.create_table(
        "fan_reply_controls",
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("fan_id", sa.BigInteger(), primary_key=True),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("mode IN ('rules', 'ai', 'human')", name="ck_fan_reply_control_mode"),
    )


def downgrade() -> None:
    if any(script.revision == TWIN_REVISION for script in context.script.walk_revisions()):
        return
    if sa.inspect(op.get_bind()).has_table("fan_reply_controls"):
        op.drop_table("fan_reply_controls")

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0154_of_learned_words"
down_revision = "0153_fan_of_gone"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("of_learned_words"):
        op.create_table(
            "of_learned_words",
            sa.Column("word", sa.String(32), primary_key=True),
            sa.Column("account_id", sa.String(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("of_learned_words"):
        op.drop_table("of_learned_words")

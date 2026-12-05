from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0153_fan_of_gone"
down_revision = "0152_left_link_gen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if all(col["name"] != "of_gone_at" for col in sa.inspect(op.get_bind()).get_columns("fans")):
        op.add_column("fans", sa.Column("of_gone_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if any(col["name"] == "of_gone_at" for col in sa.inspect(op.get_bind()).get_columns("fans")):
        with op.batch_alter_table("fans") as batch:
            batch.drop_column("of_gone_at")

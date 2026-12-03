from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0151_left_pending_failure"
down_revision = "0149_left_creators"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("left_pending")
    if all(col["name"] != "failure" for col in columns):
        op.add_column("left_pending", sa.Column("failure", sa.Text()))


def downgrade() -> None:
    with op.batch_alter_table("left_pending") as batch:
        batch.drop_column("failure")

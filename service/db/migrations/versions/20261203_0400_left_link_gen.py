from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0152_left_link_gen"
down_revision = "0151_left_pending_failure"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if all(col["name"] != "link_gen" for col in insp.get_columns("left_creators")):
        op.add_column("left_creators", sa.Column("link_gen", sa.Integer(), nullable=True))


def downgrade() -> None:
    if "left_pending" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "left_pending",
            sa.Column("account_id", sa.String, primary_key=True),
            sa.Column("platform", sa.String, nullable=False),
            sa.Column("left_at", sa.DateTime, nullable=False),
            sa.Column("by_user_id", sa.String, nullable=True),
            sa.Column("failure", sa.Text(), nullable=True),
        )
    with op.batch_alter_table("left_creators") as batch:
        batch.drop_column("link_gen")

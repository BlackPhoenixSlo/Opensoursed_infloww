from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0205_fan_is_performer"
down_revision: str | Sequence[str] | None = "0204_mass_composer_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IX = "ix_fans_is_performer"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("fans"):
        return
    if "is_performer" not in {c["name"] for c in insp.get_columns("fans")}:
        op.add_column("fans", sa.Column("is_performer", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index(
        _IX,
        "fans",
        ["account_id", "fan_id", "is_performer", "source"],
        if_not_exists=True,
        sqlite_where=sa.text("is_performer IS 1 OR source = 'creator_we_follow'"),
        postgresql_where=sa.text("is_performer IS TRUE OR source = 'creator_we_follow'"),
    )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("fans"):
        return
    op.drop_index(_IX, "fans", if_exists=True)
    if "is_performer" in {c["name"] for c in insp.get_columns("fans")}:
        op.drop_column("fans", "is_performer")

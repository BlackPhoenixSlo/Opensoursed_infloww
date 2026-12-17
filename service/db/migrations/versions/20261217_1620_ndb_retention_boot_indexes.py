from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0202_ndb_retention_boot_indexes"
down_revision: str | Sequence[str] | None = "0201_ndb_fans_spend_order_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("automation_runs"):
        op.create_index(
            "ix_automation_runs_running",
            "automation_runs",
            ["status"],
            if_not_exists=True,
            sqlite_where=sa.text("status = 'running'"),
            postgresql_where=sa.text("status = 'running'"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("automation_runs"):
        op.drop_index("ix_automation_runs_running", "automation_runs", if_exists=True)

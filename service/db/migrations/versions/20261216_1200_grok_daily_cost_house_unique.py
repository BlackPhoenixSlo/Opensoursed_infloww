from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0194_grok_house_unique"
down_revision: str | Sequence[str] | None = "0193_creator_sales_archive"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "uq_grok_daily_cost_house"
_WHERE = "account_id IS NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("grok_daily_cost"):
        return
    dups = bind.execute(sa.text(
        "SELECT day, provider, SUM(cost_cents), SUM(call_count), MAX(is_capped), MAX(updated_at) "
        "FROM grok_daily_cost WHERE account_id IS NULL "
        "GROUP BY day, provider HAVING COUNT(*) > 1"
    )).fetchall()
    for day, provider, cost_cents, call_count, is_capped, updated_at in dups:
        bind.execute(
            sa.text("DELETE FROM grok_daily_cost WHERE account_id IS NULL AND day = :d AND provider = :p"),
            {"d": day, "p": provider},
        )
        bind.execute(
            sa.text(
                "INSERT INTO grok_daily_cost (day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
                "VALUES (:d, NULL, :p, :c, :n, :cap, :u)"
            ),
            {"d": day, "p": provider, "c": cost_cents, "n": call_count, "cap": is_capped, "u": updated_at},
        )
    op.create_index(
        _INDEX,
        "grok_daily_cost",
        ["day", "provider"],
        unique=True,
        if_not_exists=True,
        sqlite_where=sa.text(_WHERE),
        postgresql_where=sa.text(_WHERE),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("grok_daily_cost"):
        op.drop_index(_INDEX, "grok_daily_cost", if_exists=True)

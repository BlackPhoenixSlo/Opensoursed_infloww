from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0203_sub_cohort"
down_revision: str | Sequence[str] | None = "0202_ndb_retention_boot_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sub_cohort"
_TS = "json_extract(payload_json, '$.subscribed.timestamp')"
_FAN = "json_extract(payload_json, '$.subscribed.user.id')"
_SEED = f"""
INSERT OR IGNORE INTO sub_cohort (account_id, fan_id, subscribe_at)
SELECT account_id, fan, strftime('%Y-%m-%d %H:%M:%f', COALESCE(at, received_at)) || '000' FROM (
  SELECT account_id, received_at,
    CAST({_FAN} AS INTEGER) AS fan,
    CASE WHEN typeof({_TS}) IN ('integer', 'real')
           THEN datetime(CASE WHEN {_TS} > 100000000000 THEN {_TS} / 1000.0 ELSE {_TS} END, 'unixepoch')
         WHEN typeof({_TS}) = 'text' THEN datetime({_TS}) END AS at
  FROM event_inbox
  WHERE event_type = 'subscribed' AND json_valid(payload_json)
    AND account_id IN (SELECT id FROM accounts)
) WHERE fan > 0
"""


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _TABLE in tables:
        return
    op.create_table(
        _TABLE,
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("fan_id", sa.BigInteger(), nullable=False),
        sa.Column("subscribe_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"],
            name="fk_sub_cohort_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "fan_id", "subscribe_at", name="pk_sub_cohort"),
    )
    op.create_index("ix_sub_cohort_account_at", _TABLE, ["account_id", "subscribe_at"])
    if "event_inbox" in tables:
        op.execute(sa.text(_SEED))


def downgrade() -> None:
    if _TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(_TABLE)

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0164_perf_events_v2"
down_revision: str | Sequence[str] | None = "0163_relay_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "perf_events"
_COLUMNS = (
    ("v", sa.SmallInteger),
    ("doc_id", sa.String(36)),
    ("seq", sa.Integer),
    ("fg_ms", sa.Integer),
    ("start_ms", sa.BigInteger),
    ("trigger", sa.String(8)),
    ("cell", sa.String(32)),
    ("app_version", sa.String(40)),
    ("skew_ms", sa.Integer),
    ("rid", sa.String(16)),
)
_INDEXES = (
    ("ix_perf_events_chatter_ts", ["chatter_id", "client_ts_ms"]),
    ("ix_perf_events_emp_ts", ["employee_id", "client_ts_ms"]),
    ("ix_perf_events_acct_ts", ["account_id", "client_ts_ms"]),
    ("ix_perf_events_kind_received", ["kind", "received_at"]),
)
_UNIQUE = "ux_perf_events_doc_seq"
_DEDUPE = (
    "DELETE FROM perf_events WHERE doc_id IS NOT NULL AND seq IS NOT NULL AND id NOT IN ("
    "SELECT CASE WHEN MAX(id) = (SELECT MAX(id) FROM perf_events) THEN MAX(id) ELSE MIN(id) END "
    "FROM perf_events WHERE doc_id IS NOT NULL AND seq IS NOT NULL GROUP BY doc_id, seq)")


def _cols() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        return
    live = _cols()
    for name, type_ in _COLUMNS:
        if name not in live:
            op.add_column(_TABLE, sa.Column(name, type_, nullable=True))
    for name, cols in _INDEXES:
        op.create_index(name, _TABLE, cols, if_not_exists=True)
    live_ix = {ix["name"]: ix for ix in sa.inspect(op.get_bind()).get_indexes(_TABLE)}
    ux = live_ix.get(_UNIQUE)
    if ux is not None and not (ux.get("unique") and list(ux.get("column_names") or ()) == ["doc_id", "seq"]
                               and not any(k.endswith("_where") and v is not None
                                           for k, v in (ux.get("dialect_options") or {}).items())):
        op.drop_index(_UNIQUE, _TABLE)
        ux = None
    if ux is None:
        op.execute(_DEDUPE)
        op.create_index(_UNIQUE, _TABLE, ["doc_id", "seq"], unique=True)


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        return
    op.drop_index(_UNIQUE, _TABLE, if_exists=True)
    for name, _cols_ in _INDEXES:
        op.drop_index(name, _TABLE, if_exists=True)
    live = _cols()
    with op.batch_alter_table(_TABLE) as b:
        for name, _type in _COLUMNS:
            if name in live:
                b.drop_column(name)

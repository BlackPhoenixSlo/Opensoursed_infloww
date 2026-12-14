import sqlalchemy as sa
from alembic import op

revision = "0186_owner_token_access"
down_revision = "0185_ndb_funnel_state_fan_index"
branch_labels = None
depends_on = None

_TABLE, _COL = "owner_tokens", "access"


def _cols() -> set[str]:
    insp = sa.inspect(op.get_bind())
    return {c["name"] for c in insp.get_columns(_TABLE)} if insp.has_table(_TABLE) else set()


def upgrade() -> None:
    cols = _cols()
    if cols and _COL not in cols:
        op.add_column(_TABLE, sa.Column(_COL, sa.String(8), nullable=False, server_default="full"))


def downgrade() -> None:
    if _COL in _cols():
        op.execute(sa.text(f"DELETE FROM {_TABLE} WHERE {_COL} IS NULL OR {_COL} <> 'full'"))
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COL)

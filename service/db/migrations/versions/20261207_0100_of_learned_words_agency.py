import sqlalchemy as sa
from alembic import op

revision = "0155_of_learned_words_agency"
down_revision = "0154_of_learned_words"
branch_labels = None
depends_on = None

_TABLE = "of_learned_word_agencies"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("word", sa.String(32), sa.ForeignKey("of_learned_words.word", ondelete="CASCADE"),
                      primary_key=True),
            sa.Column("agency_user_id", sa.String(), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        op.drop_table(_TABLE)

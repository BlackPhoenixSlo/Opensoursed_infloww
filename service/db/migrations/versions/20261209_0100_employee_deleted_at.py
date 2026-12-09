import sqlalchemy as sa
from alembic import op

revision = "0156_employee_deleted_at"
down_revision = "0155_of_learned_words_agency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("employees")}
    if "deleted_at" not in cols:
        with op.batch_alter_table("employees") as b:
            b.add_column(sa.Column("deleted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("employees")}
    if "deleted_at" in cols:
        # Native DROP COLUMN: a batch recreate's rename-back fails on init_db's triggers that read employees.
        op.execute("ALTER TABLE employees DROP COLUMN deleted_at")

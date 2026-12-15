from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0191_training_mode"
down_revision: str | Sequence[str] | None = "0190_vault_hide_standard_folders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
TWIN_REVISIONS = ("0130_training_mode", "0131_training_evaluations", "0150_training_coaching",
                  "0154_training_assignments")


def _now():
    return sa.text("CURRENT_TIMESTAMP")


def _tables():
    return {
        "training_configs": ([
            sa.Column("agency_user_id", sa.String(), primary_key=True),
            sa.Column("config_json", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_now()),
        ], []),
        "training_sessions": ([
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("agency_user_id", sa.String(), nullable=False),
            sa.Column("trainee_key", sa.String(), nullable=False),
            sa.Column("trainee_name", sa.String(), nullable=False),
            sa.Column("scenario", sa.String(), nullable=False),
            sa.Column("fan_type", sa.String(), nullable=False),
            sa.Column("difficulty_json", sa.Text(), nullable=False),
            sa.Column("seed", sa.Integer(), nullable=False),
            sa.Column("state_json", sa.Text(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("writer", sa.String()),
            sa.Column("score_total", sa.Integer()),
            sa.Column("score_json", sa.Text()),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_now()),
            sa.Column("ended_at", sa.DateTime()),
        ], [("ix_training_sessions_agency_time", ["agency_user_id", "created_at"]),
            ("ix_training_sessions_trainee", ["agency_user_id", "trainee_key"])]),
        "training_messages": ([
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("training_sessions.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("side", sa.String(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("media_json", sa.Text()),
            sa.Column("price_cents", sa.Integer(), nullable=False),
            sa.Column("ppv_status", sa.String()),
            sa.Column("block_json", sa.Text()),
            sa.Column("turn", sa.Integer(), nullable=False),
            sa.Column("visible_at", sa.DateTime(), nullable=False, server_default=_now()),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now()),
        ], [("ix_training_messages_session", ["session_id", "id"])]),
        "training_evaluations": ([
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("training_sessions.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("rubric_version", sa.Integer(), nullable=False),
            sa.Column("score_total", sa.Integer(), nullable=False),
            sa.Column("score_json", sa.Text(), nullable=False),
            sa.Column("created_by", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now()),
        ], [("ix_training_evaluations_session", ["session_id", "id"])]),
        "training_notes": ([
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("training_sessions.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("message_id", sa.Integer(), nullable=True),
            sa.Column("author_key", sa.String(), nullable=False),
            sa.Column("author_name", sa.String(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now()),
        ], [("ix_training_notes_session", ["session_id", "id"])]),
        "training_supervisors": ([
            sa.Column("agency_user_id", sa.String(), primary_key=True),
            sa.Column("trainee_key", sa.String(), primary_key=True),
            sa.Column("supervisor_key", sa.String(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_now()),
        ], []),
        "training_assignments": ([
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("agency_user_id", sa.String(), nullable=False),
            sa.Column("trainee_key", sa.String(), nullable=False),
            sa.Column("scenario", sa.String(), nullable=False),
            sa.Column("fan_type", sa.String(), nullable=True),
            sa.Column("difficulty_json", sa.Text(), nullable=True),
            sa.Column("meter_hidden", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("recheck_of", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default="assigned"),
            sa.Column("session_id", sa.Integer(), nullable=True),
            sa.Column("score_total", sa.Integer(), nullable=True),
            sa.Column("created_by", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now()),
            sa.Column("done_at", sa.DateTime(), nullable=True),
        ], [("ix_training_assignments_trainee", ["agency_user_id", "trainee_key", "status"])]),
    }


# has_table guard: Twin creates the same tables under its own revisions; merging either way stays a no-op.
def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for name, (columns, indexes) in _tables().items():
        if not insp.has_table(name):
            op.create_table(name, *columns)
            existing: set[str] = set()
        else:
            get_ix = getattr(insp, "get_indexes", None)
            existing = {ix["name"] for ix in get_ix(name) if ix.get("name")} if callable(get_ix) else {ix for ix, _ in indexes}
        for ix, cols in indexes:
            if ix not in existing:
                op.create_index(ix, name, cols)


def downgrade() -> None:
    if any(script.revision in TWIN_REVISIONS for script in context.script.walk_revisions()):
        return
    for name in reversed(list(_tables())):
        if sa.inspect(op.get_bind()).has_table(name):
            op.drop_table(name)

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, _ts_now


class TrainingConfig(Base):
    __tablename__ = "training_configs"

    agency_user_id: Mapped[str] = mapped_column(String, primary_key=True)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = _ts_now()


class TrainingSession(Base):
    __tablename__ = "training_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agency_user_id: Mapped[str] = mapped_column(String, nullable=False)
    trainee_key: Mapped[str] = mapped_column(String, nullable=False)
    trainee_name: Mapped[str] = mapped_column(String, nullable=False)
    scenario: Mapped[str] = mapped_column(String, nullable=False)
    fan_type: Mapped[str] = mapped_column(String, nullable=False)
    difficulty_json: Mapped[str] = mapped_column(Text, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    state_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")
    writer: Mapped[str | None] = mapped_column(String)
    score_total: Mapped[int | None] = mapped_column(Integer)
    score_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts_now()
    updated_at: Mapped[datetime] = _ts_now()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (
        Index("ix_training_sessions_agency_time", "agency_user_id", "created_at"),
        Index("ix_training_sessions_trainee", "agency_user_id", "trainee_key"),
    )


class TrainingMessage(Base):
    __tablename__ = "training_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("training_sessions.id", ondelete="CASCADE"), nullable=False)
    side: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    media_json: Mapped[str | None] = mapped_column(Text)
    price_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ppv_status: Mapped[str | None] = mapped_column(String)
    block_json: Mapped[str | None] = mapped_column(Text)
    turn: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    visible_at: Mapped[datetime] = _ts_now()
    created_at: Mapped[datetime] = _ts_now()

    __table_args__ = (Index("ix_training_messages_session", "session_id", "id"),)


class TrainingEvaluation(Base):
    __tablename__ = "training_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("training_sessions.id", ondelete="CASCADE"), nullable=False)
    rubric_version: Mapped[int] = mapped_column(Integer, nullable=False)
    score_total: Mapped[int] = mapped_column(Integer, nullable=False)
    score_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = _ts_now()

    __table_args__ = (Index("ix_training_evaluations_session", "session_id", "id"),)


class TrainingNote(Base):
    __tablename__ = "training_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("training_sessions.id", ondelete="CASCADE"), nullable=False)
    message_id: Mapped[int | None] = mapped_column(Integer)
    author_key: Mapped[str] = mapped_column(String, nullable=False)
    author_name: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _ts_now()

    __table_args__ = (Index("ix_training_notes_session", "session_id", "id"),)


class TrainingSupervisor(Base):
    __tablename__ = "training_supervisors"

    agency_user_id: Mapped[str] = mapped_column(String, primary_key=True)
    trainee_key: Mapped[str] = mapped_column(String, primary_key=True)
    supervisor_key: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = _ts_now()


class TrainingAssignment(Base):
    __tablename__ = "training_assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agency_user_id: Mapped[str] = mapped_column(String, nullable=False)
    trainee_key: Mapped[str] = mapped_column(String, nullable=False)
    scenario: Mapped[str] = mapped_column(String, nullable=False)
    fan_type: Mapped[str | None] = mapped_column(String)
    difficulty_json: Mapped[str | None] = mapped_column(Text)
    meter_hidden: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(Text)
    recheck_of: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, nullable=False, default="assigned")
    session_id: Mapped[int | None] = mapped_column(Integer)
    score_total: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = _ts_now()
    done_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (Index("ix_training_assignments_trainee", "agency_user_id", "trainee_key", "status"),)

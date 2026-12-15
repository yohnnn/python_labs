"""Таблицы PostgreSQL. Внешние ключи не позволяют потерять источник отчёта."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .executor import Status


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid4().hex


class Base(DeclarativeBase):
    pass


class StoredSubmission(Base):
    __tablename__ = "submissions"

    submission_id: Mapped[str] = mapped_column(primary_key=True)
    student_id: Mapped[str]
    assignment_id: Mapped[str] = mapped_column(index=True)
    submission_hash: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class AnalysisJob(Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','timed_out','cancelled')",
            name="ck_job_status",
        ),
        CheckConstraint("attempt_no > 0", name="ck_attempt"),
        Index("ix_jobs_pick", "status", "created_at"),
    )

    job_id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    correlation_id: Mapped[str] = mapped_column(default=new_id)
    retry_count: Mapped[int] = mapped_column(default=0, server_default="0")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requester: Mapped[str]
    idempotency_key: Mapped[str]
    submission_id: Mapped[str] = mapped_column(ForeignKey("submissions.submission_id"), index=True)
    submission_hash: Mapped[str]
    analyzer_id: Mapped[str]
    analyzer_version: Mapped[str]
    config_hash: Mapped[str]
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(default=Status.QUEUED)
    attempt_no: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None]


class StoredReport(Base):
    __tablename__ = "analysis_reports"

    report_id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("analysis_jobs.job_id"), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class JobAttempt(Base):
    __tablename__ = "job_attempts"

    job_id: Mapped[str] = mapped_column(ForeignKey("analysis_jobs.job_id"), primary_key=True)
    attempt_no: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float | None]
    error_code: Mapped[str | None]


class TeacherDecision(Base):
    __tablename__ = "teacher_decisions"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('no_issue','needs_clarification','policy_violation')",
            name="ck_decision_outcome",
        ),
        CheckConstraint(
            "outcome <> 'policy_violation' OR rationale ~ '[^[:space:]]'",
            name="ck_policy_rationale",
        ),
    )

    decision_id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    report_id: Mapped[str] = mapped_column(ForeignKey("analysis_reports.report_id"), index=True)
    teacher_id: Mapped[str]
    outcome: Mapped[str]
    rationale: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

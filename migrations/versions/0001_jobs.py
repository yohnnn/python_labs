"""Сдачи, задания и канонический отчёт."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_jobs"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "submissions",
        sa.Column("submission_id", sa.String(), primary_key=True),
        sa.Column("student_id", sa.String(), nullable=False),
        sa.Column("assignment_id", sa.String(), nullable=False, index=True),
        sa.Column("submission_hash", sa.String(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
    )
    op.create_table(
        "analysis_jobs",
        sa.Column("job_id", sa.String(), primary_key=True),
        sa.Column("requester", sa.String(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column(
            "submission_id",
            sa.String(),
            sa.ForeignKey("submissions.submission_id"),
            nullable=False,
            index=True,
        ),
        sa.Column("submission_hash", sa.String(), nullable=False),
        sa.Column("analyzer_id", sa.String(), nullable=False),
        sa.Column("analyzer_version", sa.String(), nullable=False),
        sa.Column("config_hash", sa.String(), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String()),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','timed_out','cancelled')",
            name="ck_job_status",
        ),
        sa.CheckConstraint("attempt_no > 0", name="ck_attempt"),
    )
    op.create_index("ix_jobs_pick", "analysis_jobs", ["status", "created_at"])
    op.create_table(
        "analysis_reports",
        sa.Column("report_id", sa.String(), primary_key=True),
        sa.Column(
            "job_id",
            sa.String(),
            sa.ForeignKey("analysis_jobs.job_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("analysis_reports")
    op.drop_table("analysis_jobs")
    op.drop_table("submissions")

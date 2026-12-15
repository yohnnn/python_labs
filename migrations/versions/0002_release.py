"""Повторы, история попыток и ручные решения."""

import sqlalchemy as sa
from alembic import op

revision = "0002_release"
down_revision = "0001_jobs"


def upgrade() -> None:
    op.add_column("analysis_jobs", sa.Column("correlation_id", sa.String()))
    op.execute("UPDATE analysis_jobs SET correlation_id = job_id")
    op.alter_column("analysis_jobs", "correlation_id", nullable=False)

    op.add_column(
        "analysis_jobs", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("analysis_jobs", sa.Column("next_run_at", sa.DateTime(timezone=True)))

    op.create_table(
        "job_attempts",
        sa.Column("job_id", sa.String(), sa.ForeignKey("analysis_jobs.job_id"), primary_key=True),
        sa.Column("attempt_no", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("duration_ms", sa.Float()),
        sa.Column("error_code", sa.String()),
    )
    # Переносим и историю, и незавершённую работу тега lab-3 без нового анализа.
    op.execute("""
        INSERT INTO job_attempts
            (job_id, attempt_no, status, started_at, finished_at, duration_ms, error_code)
        SELECT job_id, attempt_no, status, started_at, finished_at,
               EXTRACT(EPOCH FROM (finished_at - started_at)) * 1000, error_code
        FROM analysis_jobs WHERE started_at IS NOT NULL
    """)

    op.create_table(
        "teacher_decisions",
        sa.Column("decision_id", sa.String(), primary_key=True),
        sa.Column(
            "report_id",
            sa.String(),
            sa.ForeignKey("analysis_reports.report_id"),
            nullable=False,
            index=True,
        ),
        sa.Column("teacher_id", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("rationale", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('no_issue','needs_clarification','policy_violation')",
            name="ck_decision_outcome",
        ),
        sa.CheckConstraint(
            "outcome <> 'policy_violation' OR rationale ~ '[^[:space:]]'",
            name="ck_policy_rationale",
        ),
    )


def downgrade() -> None:
    op.drop_table("teacher_decisions")
    op.drop_table("job_attempts")
    op.drop_column("analysis_jobs", "next_run_at")
    op.drop_column("analysis_jobs", "retry_count")
    op.drop_column("analysis_jobs", "correlation_id")

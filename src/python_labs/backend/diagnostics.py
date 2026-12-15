"""Логируем только поля из белого списка; исключения и payload в журнал не попадают."""

import json
import logging
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..domain import LabError
from .config import Principal
from .executor import Status
from .models import AnalysisJob, JobAttempt, StoredSubmission

logger = logging.getLogger("python_labs.jobs")


def enable_logging() -> None:
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())
    logger.setLevel(logging.INFO)
    logger.propagate = False


@dataclass(frozen=True)
class JobEvent:
    correlation_id: str
    job_id: str
    attempt_no: int
    status: str
    duration_ms: float
    error_code: str | None
    analyzer_version: str

    @classmethod
    def from_job(cls, job: AnalysisJob, duration_ms: float = 0.0) -> "JobEvent":
        return cls(
            job.correlation_id,
            job.job_id,
            job.attempt_no,
            job.status,
            round(duration_ms, 3),
            job.error_code,
            job.analyzer_version,
        )

    def emit(self) -> None:
        logger.info(json.dumps(vars(self)))


async def summary(session: AsyncSession, actor: Principal) -> dict[str, object]:
    if actor.role != "teacher":
        raise LabError("forbidden", "role", "сводка доступна только преподавателю")
    visible = (
        select(AnalysisJob.job_id, AnalysisJob.status)
        .join(StoredSubmission)
        .where(StoredSubmission.assignment_id.in_(actor.assignments))
        .subquery()
    )
    counts = {state.value: 0 for state in Status}
    records = await session.execute(
        select(visible.c.status, func.count()).group_by(visible.c.status)
    )
    counts.update({status: count for status, count in records})
    elapsed = await session.scalar(
        select(func.sum(JobAttempt.duration_ms)).join(
            visible, JobAttempt.job_id == visible.c.job_id
        )
    )
    retries = await session.scalar(
        select(func.sum(AnalysisJob.retry_count)).join(
            visible, AnalysisJob.job_id == visible.c.job_id
        )
    )
    return {
        "by_status": counts,
        "duration_ms": round(float(elapsed or 0), 3),
        "retries": retries or 0,
    }

"""Обработка сохранённых заданий PostgreSQL. Вычисление не удерживает транзакцию."""

from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..domain import Assignment, digest
from ..schemas import SubmissionInput
from .analysis import VERSIONS, Work
from .database import STORAGE_ERRORS
from .diagnostics import JobEvent
from .executor import Lease, Outcome, Status
from .models import (
    AnalysisJob,
    JobAttempt,
    StoredReport,
    StoredSubmission,
    utcnow,
)
from .retry import RetryPolicy, TransientError


async def end_attempt(session: AsyncSession, job: AnalysisJob, result: Outcome) -> JobEvent:
    """Вызывающий заблокировал job. Завершённые попытки больше не меняются."""
    job.status, job.error_code, job.finished_at = result.status, result.error_code, utcnow()
    duration = 0.0
    if job.started_at is not None:
        attempt = await session.get(JobAttempt, (job.job_id, job.attempt_no))
        if attempt is None or attempt.finished_at is not None:
            raise RuntimeError("нет активной попытки")
        duration = round(max(0.0, (job.finished_at - attempt.started_at).total_seconds() * 1000), 3)
        attempt.duration_ms = duration
        attempt.status = job.status
        attempt.error_code = job.error_code
        attempt.finished_at = job.finished_at
    return JobEvent.from_job(job, duration)


class JobQueue:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], retry: RetryPolicy | None = None
    ) -> None:
        self.sessions, self.retry = sessions, retry or RetryPolicy()

    async def recover(self) -> None:
        # Только один экземпляр API. При восстановлении старый пул уже остановлен.
        events = []
        async with self.sessions.begin() as session:
            interrupted = await session.scalars(
                select(AnalysisJob).where(AnalysisJob.status == Status.RUNNING).with_for_update()
            )
            for job in interrupted:
                outcome = Outcome(Status.FAILED, error_code="interrupted")
                events.extend(await self._transition(session, job, outcome))
        for event in events:
            event.emit()

    async def claim(self) -> Lease | None:
        async with self.sessions.begin() as session:
            job = await session.scalar(
                select(AnalysisJob)
                .where(
                    AnalysisJob.status == Status.QUEUED,
                    or_(AnalysisJob.next_run_at.is_(None), AnalysisJob.next_run_at <= utcnow()),
                )
                .order_by(AnalysisJob.created_at, AnalysisJob.job_id)
                .limit(1)
                .with_for_update(of=AnalysisJob, skip_locked=True)
            )
            if job is None:
                return None
            job.status, job.started_at = Status.RUNNING, utcnow()
            session.add(
                JobAttempt(
                    job_id=job.job_id,
                    attempt_no=job.attempt_no,
                    started_at=job.started_at,
                    status=job.status,
                )
            )
        JobEvent.from_job(job).emit()
        return Lease(job.job_id, job.attempt_no)

    async def load(self, lease: Lease) -> Work:
        try:
            async with self.sessions() as session:
                job = await session.get(AnalysisJob, lease.job_id)
                if (
                    job is None
                    or job.status != Status.RUNNING
                    or job.attempt_no != lease.attempt_no
                ):
                    raise ValueError("попытка больше не активна")
                if (
                    job.analyzer_version != VERSIONS.get(job.analyzer_id)
                    or digest(job.config) != job.config_hash
                ):
                    raise ValueError("изменилась версия анализатора или конфигурация")
                ids = job.config.get("references", [])
                rows = await session.scalars(
                    select(StoredSubmission).where(
                        StoredSubmission.submission_id.in_([job.submission_id, *ids])
                    )
                )
                items = {
                    row.submission_id: SubmissionInput.model_validate(row.payload).to_domain()
                    for row in rows
                }
                return Work(
                    items[job.submission_id],
                    Assignment(**job.config["assignment"]),
                    job.analyzer_id,
                    tuple(items[sid] for sid in ids),
                    job.config.get("threshold", 0.16),
                )
        except STORAGE_ERRORS as exc:
            raise TransientError from exc

    async def _transition(
        self, session: AsyncSession, job: AnalysisJob, outcome: Outcome
    ) -> list[JobEvent]:
        if outcome.status == Status.SUCCEEDED:
            result = outcome.report
            if (
                result is None
                or result.submission_id != job.submission_id
                or result.analyzer_id != job.analyzer_id
                or result.analyzer_version != job.analyzer_version
                or result.config_hash != digest(job.config["assignment"])
            ):
                outcome = Outcome(Status.FAILED, error_code="invalid_report")
            else:
                session.add(StoredReport(job_id=job.job_id, payload=asdict(result)))
        events = [await end_attempt(session, job, outcome)]
        if outcome.status == Status.FAILED:
            delay = self.retry.delay(job.retry_count, outcome.error_code)
            if delay is not None:
                job.retry_count += 1
                job.next_run_at = utcnow() + timedelta(seconds=delay)
                job.attempt_no += 1
                job.status = Status.QUEUED
                job.started_at = job.finished_at = job.error_code = None
                events.append(JobEvent.from_job(job))
        return events

    async def finish(self, lease: Lease, outcome: Outcome) -> None:
        """Граница атомарности: отчёт + job + попытка или отложенный повтор."""
        async with self.sessions.begin() as session:
            job = await session.get(AnalysisJob, lease.job_id, with_for_update=True)
            if job is None or job.status != Status.RUNNING or job.attempt_no != lease.attempt_no:
                return  # Поздний результат отменённой или старой попытки.
            events = await self._transition(session, job, outcome)
        for event in events:
            event.emit()

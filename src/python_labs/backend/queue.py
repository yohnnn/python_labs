"""Очередь на PostgreSQL: блокировка удерживается только на переходе состояния."""

from dataclasses import asdict

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..domain import Assignment, digest
from ..schemas import SubmissionInput
from .analysis import VERSIONS, Work
from .executor import Lease, Outcome, Status
from .models import AnalysisJob, StoredReport, StoredSubmission, utcnow


class JobQueue:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def recover(self) -> None:
        # Только один процесс приложения. Очередь останется, прерванные
        # вычисления на этапе ЛР 3 нужно повторять вручную с новым ключом.
        async with self.sessions.begin() as session:
            await session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.status == Status.RUNNING)
                .values(status=Status.FAILED, error_code="interrupted", finished_at=utcnow())
            )

    async def claim(self) -> Lease | None:
        async with self.sessions.begin() as session:
            job = await session.scalar(
                select(AnalysisJob)
                .where(AnalysisJob.status == Status.QUEUED)
                .order_by(AnalysisJob.created_at, AnalysisJob.job_id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            job.status = Status.RUNNING
            job.started_at = utcnow()
            return Lease(job.job_id, job.attempt_no)

    async def load(self, lease: Lease) -> Work:
        async with self.sessions() as session:
            job = await session.get(AnalysisJob, lease.job_id)
            if job is None or job.status != Status.RUNNING or job.attempt_no != lease.attempt_no:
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

    async def finish(self, lease: Lease, outcome: Outcome) -> None:
        async with self.sessions.begin() as session:
            job = await session.get(AnalysisJob, lease.job_id, with_for_update=True)
            if job is None or job.status != Status.RUNNING or job.attempt_no != lease.attempt_no:
                return  # отменённое задание и поздний ответ не заменяют результат
            if outcome.status == Status.SUCCEEDED:
                result = outcome.report
                if (
                    result is None
                    or result.submission_id != job.submission_id
                    or result.analyzer_id != job.analyzer_id
                    or result.analyzer_version != job.analyzer_version
                ):
                    raise ValueError("отчёт не соответствует заданию")
                session.add(StoredReport(job_id=job.job_id, payload=asdict(result)))
            job.status = outcome.status
            job.error_code = outcome.error_code
            job.finished_at = utcnow()

"""Приём и чтение по Principal. Одна короткая транзакция на каждый запрос."""

from dataclasses import asdict
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..domain import Assignment, LabError, digest
from ..schemas import SubmissionInput
from .analysis import VERSIONS
from .config import Principal
from .executor import Status
from .models import AnalysisJob, StoredReport, StoredSubmission, utcnow


def not_found() -> LabError:
    return LabError("not_found", "id", "объект не найден")


async def accessible(session: AsyncSession, actor: Principal, sid: str) -> StoredSubmission:
    row = await session.get(StoredSubmission, sid)
    if row is None or not actor.may_read(row.student_id, row.assignment_id):
        raise not_found()
    return row


class JobService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        assignments: dict[str, Assignment],
        queue_limit: int,
    ) -> None:
        self.sessions, self.assignments, self.queue_limit = sessions, assignments, queue_limit

    async def submit(self, actor: Principal, data: SubmissionInput) -> bool:
        if actor.role != "student" or actor.subject != data.student_id:
            raise LabError("forbidden", "student_id", "нельзя сдавать работу за другого студента")
        if data.assignment_id not in self.assignments:
            raise LabError("schema", "assignment_id", "неизвестное задание")
        if any(
            "\x00" in value
            for value in (data.submission_id, data.code, data.text, data.ai_declaration.description)
        ):
            raise LabError("schema", "submission", "PostgreSQL не поддерживает нулевой символ")
        if (
            len(data.submission_id) > 128
            or "/" in data.submission_id
            or data.submission_id in (".", "..")
        ):
            raise LabError("schema", "submission_id", "нужен ID до 128 символов без /")
        value = data.to_domain().submission_hash
        stmt = (
            insert(StoredSubmission)
            .values(
                submission_id=data.submission_id,
                student_id=data.student_id,
                assignment_id=data.assignment_id,
                submission_hash=value,
                payload=data.model_dump(mode="json"),
            )
            .on_conflict_do_nothing()
            .returning(StoredSubmission.submission_id)
        )
        async with self.sessions.begin() as session:
            if await session.scalar(stmt) is not None:
                return True
            existing = await accessible(session, actor, data.submission_id)
            if existing.submission_hash != value:
                raise LabError("conflict", "submission_id", "исходная сдача уже сохранена")
            return False

    async def enqueue(
        self,
        actor: Principal,
        sid: str,
        analyzer_id: str,
        key: str,
        threshold: float | None = None,
    ) -> AnalysisJob:
        async with self.sessions.begin() as session:
            submission = await accessible(session, actor, sid)
            # Сериализуем только приём в ограниченную очередь, не анализ и не чтение.
            await session.execute(text("SELECT pg_advisory_xact_lock(7342903)"))
            previous = await session.scalar(
                select(AnalysisJob).where(
                    AnalysisJob.requester == actor.scope, AnalysisJob.idempotency_key == key
                )
            )
            if analyzer_id not in VERSIONS:
                raise LabError("schema", "analyzer_id", "неизвестный анализатор")
            assignment = self.assignments.get(submission.assignment_id)
            if assignment is None:
                raise LabError("schema", "assignment_id", "задание отсутствует в конфигурации")
            config: dict[str, Any] = {
                "assignment": asdict(assignment),
                "version": VERSIONS[analyzer_id],
            }
            if analyzer_id == "similarity":
                # Повтор того же запроса не должен включать недавно добавленные сдачи.
                if previous and previous.analyzer_id == analyzer_id:
                    references = previous.config["references"]
                else:
                    references = list(
                        await session.scalars(
                            select(StoredSubmission.submission_id)
                            .where(
                                StoredSubmission.assignment_id == submission.assignment_id,
                                StoredSubmission.student_id != submission.student_id,
                            )
                            .order_by(StoredSubmission.submission_id)
                        )
                    )
                config.update(
                    references=references,
                    method="token",
                    threshold=0.16 if threshold is None else threshold,
                )
            elif threshold is not None:
                raise LabError("schema", "threshold", "порог применяется только к similarity")
            config_hash = digest(config)
            if previous:
                if (
                    previous.submission_hash != submission.submission_hash
                    or previous.analyzer_id != analyzer_id
                    or previous.config_hash != config_hash
                ):
                    raise LabError(
                        "conflict", "idempotency_key", "ключ уже связан с другой нагрузкой"
                    )
                return previous

            queued = await session.scalar(
                select(func.count())
                .select_from(AnalysisJob)
                .where(AnalysisJob.status == Status.QUEUED)
            )
            if queued is not None and queued >= self.queue_limit:
                raise LabError("queue_full", "queue", "очередь заполнена")

            previous_attempt = await session.scalar(
                select(func.max(AnalysisJob.attempt_no)).where(
                    AnalysisJob.submission_id == sid,
                    AnalysisJob.analyzer_id == analyzer_id,
                    AnalysisJob.config_hash == config_hash,
                )
            )
            job = AnalysisJob(
                requester=actor.scope,
                idempotency_key=key,
                submission_id=sid,
                submission_hash=submission.submission_hash,
                analyzer_id=analyzer_id,
                analyzer_version=VERSIONS[analyzer_id],
                config_hash=config_hash,
                config=config,
                attempt_no=(previous_attempt or 0) + 1,
            )
            session.add(job)
            await session.flush()
            return job

    async def get_job(self, actor: Principal, job_id: str) -> AnalysisJob:
        async with self.sessions() as session:
            job = await session.get(AnalysisJob, job_id)
            if job is None:
                raise not_found()
            await accessible(session, actor, job.submission_id)
            return job

    async def cancel(self, actor: Principal, job_id: str) -> AnalysisJob:
        async with self.sessions.begin() as session:
            job = await session.get(AnalysisJob, job_id, with_for_update=True)
            if job is None:
                raise not_found()
            await accessible(session, actor, job.submission_id)
            if job.status == Status.CANCELLED:
                return job
            if job.status not in (Status.QUEUED, Status.RUNNING):
                raise LabError("conflict", "status", "задание уже завершено")
            job.status = Status.CANCELLED
            job.error_code = "cancelled"
            job.finished_at = utcnow()
            return job

    async def reports(self, actor: Principal, sid: str) -> list[dict[str, Any]]:
        async with self.sessions() as session:
            await accessible(session, actor, sid)
            records = await session.scalars(
                select(StoredReport)
                .join(AnalysisJob)
                .where(AnalysisJob.submission_id == sid)
                .order_by(StoredReport.created_at, StoredReport.report_id)
            )
            results = []
            for row in records:
                payload = dict(row.payload)
                if actor.role == "student" and payload["analyzer_id"] == "similarity":
                    payload["explanation"] = (
                        "Нет сопоставимых кандидатов."
                        if payload["score"] is None
                        else "Показано сходство без идентификатора другой сдачи. Это не вердикт."
                    )
                results.append(
                    {
                        "report_id": row.report_id,
                        "job_id": row.job_id,
                        "created_at": row.created_at,
                        **payload,
                    }
                )
            return results

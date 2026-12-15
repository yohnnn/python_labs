"""HTTP-граница сервиса. Токен определяет пользователя, а не поля запроса."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from ..application import build_app
from ..domain import LabError
from ..schemas import StrictInput, SubmissionInput
from .analysis import Offload
from .config import Principal, Settings
from .database import STORAGE_ERRORS, engine_for
from .diagnostics import enable_logging, summary
from .executor import Adapter, Status, WorkerPool
from .models import AnalysisJob
from .queue import JobQueue
from .review import DecisionInput
from .runtime import Runtime
from .service import JobService


class AnalysisRequest(StrictInput):
    analyzer_id: str
    idempotency_key: str = Field(pattern=r"^[^\s\x00]+$", max_length=128)
    threshold: float | None = Field(default=None, gt=0, le=1, allow_inf_nan=False)


class JobView(BaseModel):
    # Не сериализуем строку ORM целиком: внутри лежат ключ и ID работ других студентов.
    model_config = ConfigDict(from_attributes=True)
    job_id: str
    correlation_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    status: Status
    attempt_no: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None


class AttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: str
    attempt_no: int
    status: Status
    started_at: datetime
    finished_at: datetime | None
    duration_ms: float | None
    error_code: str | None


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    adapter: Adapter | None = None,
) -> FastAPI:
    if settings is None:
        enable_logging()
    config = settings or Settings.from_env()
    assignments = build_app(config.assignments).assignments
    db = engine or engine_for(config.database_url)
    sessions = async_sessionmaker(db, expire_on_commit=False)
    service = JobService(sessions, assignments, config.queue_limit)
    queue = JobQueue(sessions, config.retry)
    offload = Offload(queue.load, config.concurrency_limit, config.demo_delay)
    pool = WorkerPool(
        queue, adapter or offload, limit=config.concurrency_limit, timeout=config.timeout
    )

    runtime = Runtime(queue, pool)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            await runtime.start()
            yield
        finally:
            try:
                await runtime.close()
            finally:
                await offload.close()
                if engine is None:
                    await db.dispose()

    app = FastAPI(title="Проверка лабораторных работ", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def identify(
        auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Principal:
        actor = config.tokens.get(auth.credentials) if auth else None
        if not actor:
            raise HTTPException(401, "нужен токен", headers={"WWW-Authenticate": "Bearer"})
        if not runtime.ready:
            raise HTTPException(503, "сервис восстанавливается")
        return actor

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"code": "database_unavailable"}, 503)

    for error_type in STORAGE_ERRORS:
        app.add_exception_handler(error_type, unavailable)

    @app.get("/live")
    async def live() -> dict[str, bool]:
        return {"live": True}

    @app.get("/ready")
    async def ready() -> dict[str, bool]:
        if not runtime.ready:
            raise HTTPException(503, "сервис восстанавливается")
        async with sessions() as session:
            await session.execute(select(AnalysisJob.next_run_at).limit(1))
        return {"ready": True}

    @app.get("/diagnostics")
    async def diagnostics(actor: Annotated[Principal, Depends(identify)]) -> dict[str, object]:
        async with sessions() as session:
            return await summary(session, actor)

    @app.exception_handler(LabError)
    async def domain_error(request: Request, exc: LabError) -> JSONResponse:
        codes = {"not_found": 404, "forbidden": 403, "conflict": 409, "queue_full": 429}
        return JSONResponse(exc.details(), status_code=codes.get(exc.code, 422))

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Не возвращаем целиком исходный JSON при ошибке в одном поле.
        error = exc.errors()[0]
        field = ".".join(map(str, error["loc"]))
        return JSONResponse({"code": "schema", "field": field, "message": error["msg"]}, 422)

    @app.post("/submissions", status_code=201)
    async def submit(
        data: SubmissionInput, actor: Annotated[Principal, Depends(identify)], response: Response
    ) -> dict[str, str]:
        new = await service.submit(actor, data)
        if not new:
            response.status_code = 200
        return {"submission_id": data.submission_id, "status": "accepted" if new else "duplicate"}

    @app.get("/submissions/{submission_id}")
    async def submission(
        submission_id: str, actor: Annotated[Principal, Depends(identify)]
    ) -> SubmissionInput:
        return await service.submission(actor, submission_id)

    @app.post("/submissions/{submission_id}/analysis", status_code=202)
    async def enqueue(
        submission_id: str, data: AnalysisRequest, actor: Annotated[Principal, Depends(identify)]
    ) -> JobView:
        job = await service.enqueue(
            actor, submission_id, data.analyzer_id, data.idempotency_key, data.threshold
        )
        pool.notify()
        return JobView.model_validate(job)

    @app.get("/jobs/{job_id}")
    async def status(job_id: str, actor: Annotated[Principal, Depends(identify)]) -> JobView:
        return JobView.model_validate(await service.get_job(actor, job_id))

    @app.get("/jobs/{job_id}/attempts")
    async def attempts(
        job_id: str, actor: Annotated[Principal, Depends(identify)]
    ) -> list[AttemptView]:
        rows = await service.attempts(actor, job_id)
        return [AttemptView.model_validate(row) for row in rows]

    @app.post("/jobs/{job_id}/cancel")
    async def cancel(job_id: str, actor: Annotated[Principal, Depends(identify)]) -> JobView:
        job = await service.cancel(actor, job_id)
        pool.cancel(job_id)
        return JobView.model_validate(job)

    @app.get("/submissions/{submission_id}/reports")
    async def reports(
        submission_id: str, actor: Annotated[Principal, Depends(identify)]
    ) -> list[dict[str, Any]]:
        return await service.reports(actor, submission_id)

    @app.post("/reports/{report_id}/decisions", status_code=201)
    async def decide(
        report_id: str, data: DecisionInput, actor: Annotated[Principal, Depends(identify)]
    ) -> dict[str, Any]:
        return await service.decide(actor, report_id, data)

    return app

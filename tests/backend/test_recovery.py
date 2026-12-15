"""Две точки разрыва протокола проверяются на настоящих commit в PostgreSQL."""

import asyncio
import json
import secrets
import socket
import unittest
from dataclasses import replace

import httpx
from sqlalchemy import func, select, text

from python_labs.backend.analysis import analyze_sync
from python_labs.backend.api import create_app
from python_labs.backend.config import Settings
from python_labs.backend.executor import Lease, Outcome, Status
from python_labs.backend.models import AnalysisJob, JobAttempt, StoredReport
from python_labs.backend.queue import JobQueue
from python_labs.backend.retry import RetryPolicy, TransientError
from python_labs.domain import AnalysisReport
from python_labs.schemas import SubmissionInput

from .support import (
    DATA,
    OTHER_TEACHER,
    STUDENT,
    SUBMISSIONS,
    TEACHER,
    PostgresCase,
    wait_job,
)

ANALYZE = "/submissions/s1/analysis"
REQUEST = {"analyzer_id": "length", "idempotency_key": "safe-replay"}


class RetryTests(unittest.IsolatedAsyncioTestCase):
    def test_controlled_jitter_cutoff_and_error_classes(self) -> None:
        draws = iter([0.0, 0.5, 1.0])
        policy = RetryPolicy(4, 2.0, 0.5, lambda: next(draws))
        self.assertEqual([policy.delay(i, "transient") for i in range(4)], [2, 5, 12, None])
        for code in ("invalid_code", "timeout", "adapter_error", "cancelled", None):
            self.assertIsNone(policy.delay(0, code))
        self.assertEqual(RetryPolicy(2, 70).delay(0, "interrupted"), 60)
        for args in [(0, 1.0, 0.0), (3, -1.0, 0.0), (3, 0.0, 1.1)]:
            with self.assertRaises(ValueError):
                RetryPolicy(*args)

    async def test_unavailable_database_live_not_ready(self) -> None:
        # Занятый, но не слушающий loopback-порт, без обращения к чужому серверу.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            token = secrets.token_hex(16)
            url = f"postgresql+asyncpg://user:{token}@127.0.0.1:{sock.getsockname()[1]}/test"
            app = create_app(Settings(url, {token: STUDENT}, DATA / "assignments.json"))
            with self.assertLogs("python_labs.jobs", "INFO") as logs:
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url="http://test"
                    ) as client,
                ):
                    self.assertEqual((await client.get("/live")).status_code, 200)
                    self.assertEqual((await client.get("/ready")).status_code, 503)
                    denied = await client.post(
                        "/submissions",
                        json=SUBMISSIONS[0],
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(denied.status_code, 503)
                    self.assertNotIn(token, denied.text)
            self.assertNotIn(token, str(logs.output))
            self.assertIn("database_unavailable", str(logs.output))


class RecoveryTests(PostgresCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.settings = replace(self.settings, retry=RetryPolicy(base_seconds=0))

    async def compute(self) -> tuple[Lease, Outcome]:
        await self.service.submit(STUDENT, SubmissionInput.model_validate(SUBMISSIONS[0]))
        await self.service.enqueue(STUDENT, "s1", "length", "one")
        lease = await self.queue.claim()
        assert lease is not None
        return lease, Outcome(Status.SUCCEEDED, analyze_sync(await self.queue.load(lease)))

    async def job(self, job_id: str) -> AnalysisJob:
        return await self.service.get_job(STUDENT, job_id)

    async def attempts(self, job_id: str) -> list[JobAttempt]:
        async with self.sessions() as session:
            return list(
                await session.scalars(
                    select(JobAttempt)
                    .where(JobAttempt.job_id == job_id)
                    .order_by(JobAttempt.attempt_no)
                )
            )

    async def test_crash_after_compute_before_commit(self) -> None:
        first, calculated = await self.compute()
        # Не вызываем complete. У приложения больше нет результата в памяти.
        await self.engine.dispose()
        replacement = JobQueue(self.sessions, self.settings.retry)
        await replacement.recover()
        self.assertEqual(await self.service.reports(STUDENT, "s1"), [])
        history = await self.attempts(first.job_id)
        self.assertEqual([(a.status, a.error_code) for a in history], [("failed", "interrupted")])
        second = await replacement.claim()
        assert second is not None
        self.assertEqual(second, Lease(first.job_id, 2))
        await replacement.finish(first, calculated)  # запоздалый результат прерванной попытки
        self.assertEqual(await self.service.reports(STUDENT, "s1"), [])
        result = Outcome(Status.SUCCEEDED, analyze_sync(await replacement.load(second)))
        await replacement.finish(second, result)
        await replacement.finish(second, result)
        self.assertEqual(len(await self.service.reports(STUDENT, "s1")), 1)
        self.assertEqual(
            [a.status for a in await self.attempts(first.job_id)], ["failed", "succeeded"]
        )

    async def test_crash_after_commit_before_response(self) -> None:
        lease, calculated = await self.compute()
        await self.queue.finish(lease, calculated)
        saved = await self.service.reports(STUDENT, "s1")
        self.assertEqual(len(saved), 1)
        await self.engine.dispose()
        replacement = JobQueue(self.sessions, self.settings.retry)
        await replacement.recover()
        self.assertIsNone(await replacement.claim())
        await replacement.finish(lease, calculated)
        self.assertEqual(await self.service.reports(STUDENT, "s1"), saved)
        self.assertEqual(len(await self.attempts(lease.job_id)), 1)

    async def test_transient_success_logs_and_diagnostics(self) -> None:
        secret = self.tokens[STUDENT]
        marker = "PRIVATE_SUBMISSION_CODE"
        used = 0

        async def unstable(lease: Lease) -> AnalysisReport:
            nonlocal used
            used += 1
            if used < 3:
                raise TransientError(f"{marker}: {secret}")
            return analyze_sync(await self.queue.load(lease))

        with self.assertLogs("python_labs.jobs", "INFO") as logs:
            async with self.client(unstable) as client:
                await client.post("/submissions", json={**SUBMISSIONS[0], "code": f"# {marker}"})
                job = (await client.post(ANALYZE, json=REQUEST)).json()
                done = await wait_job(client, job["job_id"], "succeeded")
                self.assertEqual(done["attempt_no"], 3)
                self.assertEqual((await client.post(ANALYZE, json=REQUEST)).json(), done)
                self.assertEqual((await client.get("/diagnostics")).status_code, 403)
                stats = (await client.get("/diagnostics", headers=self.auth(TEACHER))).json()
                self.assertEqual(stats["by_status"]["succeeded"], 1)
                self.assertEqual(stats["retries"], 2)
                self.assertGreater(stats["duration_ms"], 0)
                other = (await client.get("/diagnostics", headers=self.auth(OTHER_TEACHER))).json()
                self.assertEqual(sum(other["by_status"].values()), 0)
                self.assertEqual(other["retries"], 0)
        self.assertEqual(used, 3)
        self.assertNotIn(marker, str(logs.output))
        self.assertNotIn(secret, str(logs.output))
        self.assertNotIn(REQUEST["idempotency_key"], str(logs.output))
        entries = [json.loads(record.getMessage()) for record in logs.records]
        fields = {
            "correlation_id",
            "job_id",
            "attempt_no",
            "status",
            "duration_ms",
            "error_code",
            "analyzer_version",
        }
        self.assertTrue(all(set(e) == fields for e in entries))
        self.assertEqual({e["correlation_id"] for e in entries}, {job["correlation_id"]})
        self.assertEqual(
            [e["error_code"] for e in entries if e["status"] == "failed"], ["transient"] * 2
        )

    async def test_exhaustion_and_no_replay_of_failed_key(self) -> None:
        async def unavailable(lease: Lease) -> AnalysisReport:
            raise TransientError

        async with self.client(unavailable) as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            job_id = (await client.post(ANALYZE, json=REQUEST)).json()["job_id"]
            failed = await wait_job(client, job_id, "failed")
            self.assertEqual(failed["error_code"], "transient")
            self.assertEqual((await client.post(ANALYZE, json=REQUEST)).json(), failed)
        self.assertEqual(len(await self.attempts(job_id)), 3)
        self.assertEqual((await self.job(job_id)).retry_count, 2)
        self.assertEqual(await self.service.reports(STUDENT, "s1"), [])

    async def test_schema_and_syntax_are_permanent(self) -> None:
        async with self.client() as client:
            self.assertEqual((await client.post("/submissions", json={})).status_code, 422)
            data = {**SUBMISSIONS[0], "code": "def broken(:"}
            await client.post("/submissions", json=data)
            job_id = (await client.post(ANALYZE, json=REQUEST)).json()["job_id"]
            result = await wait_job(client, job_id, "failed")
            self.assertEqual(result["error_code"], "invalid_code")
            self.assertEqual(len(await self.attempts(job_id)), 1)
            self.assertEqual((await self.job(job_id)).retry_count, 0)

    async def test_retry_deadline_and_cancel_backoff(self) -> None:
        lease, _ = await self.compute()
        queue = JobQueue(self.sessions, RetryPolicy(2, 50, 0))
        await queue.finish(lease, Outcome(Status.FAILED, error_code="transient"))
        history = await self.attempts(lease.job_id)
        job = await self.job(lease.job_id)
        assert history[0].finished_at is not None and job.next_run_at is not None
        self.assertGreaterEqual((job.next_run_at - history[0].finished_at).total_seconds(), 50)
        self.assertIsNone(await queue.claim())
        await self.service.cancel(STUDENT, lease.job_id)
        self.assertEqual(len(await self.attempts(lease.job_id)), 1)

    async def fail_first_commit(self, table: str) -> None:
        # nextval не откатывается. Деферрируемый триггер падает только на первом COMMIT.
        async with self.engine.begin() as conn:
            await conn.execute(text("CREATE SEQUENCE test_commits"))
            await conn.execute(
                text("""
                CREATE FUNCTION reject_once() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF nextval('test_commits') = 1 THEN
                        RAISE EXCEPTION 'controlled commit error' USING ERRCODE='23514';
                    END IF;
                    RETURN NEW;
                END $$""")
            )
            await conn.execute(
                text(f"""
                CREATE CONSTRAINT TRIGGER break_commit AFTER INSERT ON {table}
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reject_once()
            """)
            )

    async def test_commit_failure_and_http_replay(self) -> None:
        await self.fail_first_commit("analysis_jobs")
        async with self.client() as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            rejected = await client.post(ANALYZE, json=REQUEST)
            self.assertEqual(rejected.status_code, 503)
            self.assertNotIn("controlled commit error", rejected.text)
            async with self.sessions() as session:
                for table in (AnalysisJob,):
                    self.assertEqual(
                        await session.scalar(select(func.count()).select_from(table)), 0
                    )
            accepted = await client.post(ANALYZE, json=REQUEST)
            self.assertEqual(accepted.status_code, 202)
            await wait_job(client, accepted.json()["job_id"], "succeeded")
            self.assertEqual(len(await self.service.reports(STUDENT, "s1")), 1)

    async def test_worker_recovers_after_failed_report_commit(self) -> None:
        await self.fail_first_commit("analysis_reports")
        async with self.client() as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            job_id = (await client.post(ANALYZE, json=REQUEST)).json()["job_id"]
            async with asyncio.timeout(10):
                while True:
                    response = await client.get(f"/jobs/{job_id}")
                    if response.status_code == 200 and response.json()["status"] == "succeeded":
                        break
                    self.assertIn(response.status_code, (200, 503))
                    await asyncio.sleep(0.02)
            self.assertEqual(
                [a.error_code for a in await self.attempts(job_id)], ["interrupted", None]
            )
            async with self.sessions() as session:
                self.assertEqual(
                    await session.scalar(select(func.count()).select_from(StoredReport)), 1
                )
            self.assertEqual((await client.get("/ready")).status_code, 200)

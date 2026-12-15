import asyncio
from dataclasses import replace

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from python_labs.backend.analysis import analyze_sync
from python_labs.backend.executor import Lease, Outcome, Status
from python_labs.domain import AnalysisReport
from python_labs.schemas import SubmissionInput

from .support import (
    OTHER_STUDENT,
    OTHER_TEACHER,
    STUDENT,
    SUBMISSIONS,
    TEACHER,
    PostgresCase,
    wait_job,
)

ANALYZE = "/submissions/s1/analysis"
REPORTS = "/submissions/s1/reports"
REQUEST = {"analyzer_id": "template", "idempotency_key": "one"}


class ApiTests(PostgresCase):
    async def test_access_and_immutable_submission(self) -> None:
        async with self.client() as client:
            data = SUBMISSIONS[0]
            denied = await client.post("/submissions", json=data, headers={"Authorization": ""})
            self.assertEqual(denied.status_code, 401)
            for actor in (OTHER_STUDENT, TEACHER):
                spoof = await client.post("/submissions", json=data, headers=self.auth(actor))
                self.assertEqual(spoof.status_code, 403)
            invalid = await client.post(
                "/submissions", json={**data, "ai_declaration": {"used": True}}
            )
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn(data["code"], invalid.text)
            for expected in [201, 200]:
                saved = await client.post("/submissions", json=data)
                self.assertEqual(saved.status_code, expected)
            conflict = await client.post("/submissions", json={**data, "code": "new"})
            self.assertEqual(conflict.status_code, 409)
            result = await client.post(ANALYZE, json=REQUEST)
            self.assertEqual(result.status_code, 202)
            job = result.json()
            self.assertEqual(
                job["submission_hash"],
                SubmissionInput.model_validate(data).to_domain().submission_hash,
            )
            await wait_job(client, job["job_id"], "succeeded")
            for actor in (OTHER_STUDENT, OTHER_TEACHER):
                headers = self.auth(actor)
                for url in (REPORTS, "/jobs/" + job["job_id"]):
                    self.assertEqual((await client.get(url, headers=headers)).status_code, 404)
                self.assertEqual(
                    (await client.post(ANALYZE, json=REQUEST, headers=headers)).status_code, 404
                )
                self.assertEqual(
                    (
                        await client.post("/jobs/" + job["job_id"] + "/cancel", headers=headers)
                    ).status_code,
                    404,
                )
            reports = (await client.get(REPORTS)).json()
            self.assertEqual(len(reports), 1)
            self.assertEqual(
                reports, (await client.get(REPORTS, headers=self.auth(TEACHER))).json()
            )
            self.assertEqual(
                (await client.post("/jobs/" + job["job_id"] + "/cancel")).status_code, 409
            )
        # Новое приложение, новый пул соединений, та же схема.
        await self.engine.dispose()
        async with self.client() as client:
            self.assertEqual((await client.get(REPORTS)).json(), reports)
            replay = await client.post(ANALYZE, json=REQUEST)
            self.assertEqual(replay.json()["job_id"], job["job_id"])
            self.assertEqual(replay.json()["status"], "succeeded")

    async def test_idempotency_and_conflict(self) -> None:
        async with self.client() as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            await client.post("/submissions", json=SUBMISSIONS[2])
            first = await client.post(ANALYZE, json=REQUEST)
            second = await client.post(ANALYZE, json=REQUEST)
            self.assertEqual((first.status_code, second.status_code), (202, 202))
            self.assertEqual(first.json()["job_id"], second.json()["job_id"])
            conflict = await client.post(ANALYZE, json={**REQUEST, "analyzer_id": "length"})
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(
                (await client.post("/submissions/s3/analysis", json=REQUEST)).status_code, 409
            )

    async def test_similarity_snapshot_and_config_conflict(self) -> None:
        async with self.client() as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            other = {
                **SUBMISSIONS[1],
                "submission_id": "private-peer",
                "code": SUBMISSIONS[0]["code"],
            }
            await client.post("/submissions", json=other, headers=self.auth(OTHER_STUDENT))
            body = {**REQUEST, "analyzer_id": "similarity", "threshold": 0.5}
            first = (await client.post(ANALYZE, json=body)).json()
            self.assertNotIn("config", first)
            await wait_job(client, first["job_id"], "succeeded")
            await client.post("/submissions", json=SUBMISSIONS[1], headers=self.auth(OTHER_STUDENT))
            self.assertEqual(
                (await client.post(ANALYZE, json=body)).json()["job_id"], first["job_id"]
            )
            self.assertEqual(
                (await client.post(ANALYZE, json={**body, "threshold": 0.7})).status_code, 409
            )
            student = await client.get(REPORTS)
            self.assertEqual(student.json()[0]["score"], 1)
            self.assertNotIn("private-peer", student.text)
            self.assertIn(
                "private-peer", (await client.get(REPORTS, headers=self.auth(TEACHER))).text
            )
            next_job = await client.post(ANALYZE, json={**body, "idempotency_key": "two"})
            self.assertNotEqual(first["config_hash"], next_job.json()["config_hash"])

    async def test_queue_limit_and_cancel_before_and_during_run(self) -> None:
        started, stopped = asyncio.Event(), asyncio.Event()

        async def hold(lease: Lease) -> AnalysisReport:
            started.set()
            try:
                await asyncio.Event().wait()
                raise AssertionError
            except asyncio.CancelledError:
                stopped.set()
                raise

        async with self.client(hold) as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            first = (await client.post(ANALYZE, json=REQUEST)).json()["job_id"]
            await asyncio.wait_for(started.wait(), 3)
            second = (await client.post(ANALYZE, json={**REQUEST, "idempotency_key": "two"})).json()
            self.assertEqual(second["status"], "queued")
            overload = await client.post(ANALYZE, json={**REQUEST, "idempotency_key": "three"})
            self.assertEqual(overload.status_code, 429)
            self.assertEqual(overload.json()["code"], "queue_full")
            self.assertEqual(
                (await client.post("/submissions", json=SUBMISSIONS[0])).status_code, 200
            )
            self.assertEqual((await client.post(ANALYZE, json=REQUEST)).json()["job_id"], first)
            for job_id in (second["job_id"], first):
                for _ in range(2):
                    cancelled = await client.post(f"/jobs/{job_id}/cancel")
                    self.assertEqual(cancelled.json()["status"], "cancelled")
            await asyncio.wait_for(stopped.wait(), 3)
            self.assertEqual((await client.get(REPORTS)).json(), [])

    async def test_timeout_and_explicit_new_attempt_after_failure(self) -> None:
        self.settings = replace(self.settings, timeout=0.2)

        async def fail(lease: Lease) -> AnalysisReport:
            if lease.attempt_no == 1:
                raise RuntimeError("controlled failure")
            await asyncio.Event().wait()
            raise AssertionError

        async with self.client(fail) as client:
            await client.post("/submissions", json=SUBMISSIONS[0])
            job_id = (await client.post(ANALYZE, json=REQUEST)).json()["job_id"]
            first = await wait_job(client, job_id, "failed")
            self.assertEqual(first["error_code"], "adapter_error")
            self.assertEqual((await client.post(ANALYZE, json=REQUEST)).json(), first)
            next_job = (
                await client.post(ANALYZE, json={**REQUEST, "idempotency_key": "two"})
            ).json()
            self.assertEqual(next_job["attempt_no"], 2)
            self.assertNotEqual(next_job["job_id"], job_id)
            last = await wait_job(client, next_job["job_id"], "timed_out")
            self.assertEqual(last["error_code"], "timeout")
            self.assertEqual((await client.get("/jobs/" + job_id)).json(), first)
            self.assertEqual((await client.get(REPORTS)).json(), [])

    async def test_atomic_save_rollback_and_late_result(self) -> None:
        await self.service.submit(STUDENT, SubmissionInput.model_validate(SUBMISSIONS[0]))
        job = await self.service.enqueue(STUDENT, "s1", "length", "one")
        lease = await self.queue.claim()
        assert lease is not None
        outcome = Outcome(Status.SUCCEEDED, analyze_sync(await self.queue.load(lease)))
        async with self.engine.begin() as conn:
            await conn.execute(
                text("ALTER TABLE analysis_reports ADD CONSTRAINT reject_insert CHECK (false)")
            )
        with self.assertRaises(IntegrityError):
            await self.queue.finish(lease, outcome)
        self.assertEqual((await self.service.get_job(STUDENT, job.job_id)).status, "running")
        self.assertEqual(await self.service.reports(STUDENT, "s1"), [])
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE analysis_reports DROP CONSTRAINT reject_insert"))
        await self.service.cancel(STUDENT, job.job_id)
        await self.queue.finish(lease, outcome)
        self.assertEqual((await self.service.get_job(STUDENT, job.job_id)).status, "cancelled")
        self.assertEqual(await self.service.reports(STUDENT, "s1"), [])

    async def test_startup_policy_for_unfinished_jobs(self) -> None:
        await self.service.submit(STUDENT, SubmissionInput.model_validate(SUBMISSIONS[0]))
        running = await self.service.enqueue(STUDENT, "s1", "length", "one")
        self.assertIsNotNone(await self.queue.claim())
        queued = await self.service.enqueue(STUDENT, "s1", "template", "two")
        async with self.client() as client:
            interrupted = await wait_job(client, running.job_id, "failed")
            self.assertEqual(interrupted["error_code"], "interrupted")
            await wait_job(client, queued.job_id, "succeeded")

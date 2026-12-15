"""Проверка обновления существующей базы с тега lab-3, а не только пустой схемы."""

import asyncio
import json
from dataclasses import asdict

from sqlalchemy import insert, text

from python_labs.backend.analysis import Work, analyze_sync
from python_labs.backend.models import StoredReport, StoredSubmission
from python_labs.domain import digest
from python_labs.schemas import SubmissionInput

from .support import STUDENT, SUBMISSIONS, PostgresCase, migrate, wait_job


class UpgradeTests(PostgresCase):
    revision = "0001_jobs"

    async def test_old_report_and_unfinished_jobs_survive_upgrade(self) -> None:
        source = SubmissionInput.model_validate(SUBMISSIONS[0]).to_domain()
        assignment = self.service.assignments["even"]
        result = analyze_sync(Work(source, assignment, "length"))
        config = {"assignment": asdict(assignment), "version": result.analyzer_version}
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(StoredSubmission).values(
                    submission_id="s1",
                    student_id="u1",
                    assignment_id="even",
                    submission_hash=source.submission_hash,
                    payload=SUBMISSIONS[0],
                )
            )
            for number, status in enumerate(("succeeded", "running", "queued"), 1):
                await conn.execute(
                    text("""
                    INSERT INTO analysis_jobs
                    (job_id, requester, idempotency_key, submission_id, submission_hash,
                     analyzer_id, analyzer_version, config_hash, config, status, attempt_no,
                     created_at, started_at, finished_at)
                    VALUES
                    (CAST(:state AS varchar),'student:u1',CAST(:state AS varchar),'s1',:submission_hash,'length',:version,
                     :config_hash, CAST(:config AS jsonb),CAST(:state AS varchar),:attempt_no,now(),
                     CASE WHEN CAST(:state AS varchar) <> 'queued' THEN now() END,
                     CASE WHEN CAST(:state AS varchar) = 'succeeded' THEN now() END)
                """),
                    {
                        "state": status,
                        "submission_hash": source.submission_hash,
                        "version": result.analyzer_version,
                        "config_hash": digest(config),
                        "config": json.dumps(config),
                        "attempt_no": number,
                    },
                )
            await conn.execute(
                insert(StoredReport).values(
                    report_id="legacy", job_id="succeeded", payload=asdict(result)
                )
            )
            await conn.run_sync(migrate, "head")
        async with self.client() as client:
            for job_id in ["queued", "running"]:
                await wait_job(client, job_id, "succeeded")
            reports = (await client.get("/submissions/s1/reports")).json()
            self.assertEqual(len(reports), 3)
            self.assertEqual(reports[0]["report_id"], "legacy")
            self.assertEqual(reports[0]["explanation"], result.explanation)
            self.assertEqual((await self.service.get_job(STUDENT, "succeeded")).attempt_no, 1)

    async def test_live_while_waiting_for_migrations(self) -> None:
        async with self.client() as client:
            self.assertEqual((await client.get("/live")).status_code, 200)
            self.assertEqual((await client.get("/ready")).status_code, 503)
            async with self.engine.begin() as conn:
                await conn.run_sync(migrate, "head")
            async with asyncio.timeout(6):
                while (await client.get("/ready")).status_code != 200:
                    await asyncio.sleep(0.05)
            self.assertEqual(
                (await client.post("/submissions", json=SUBMISSIONS[0])).status_code, 201
            )

from sqlalchemy import func, select

from python_labs.backend.models import StoredReport, TeacherDecision

from .support import (
    OTHER_STUDENT,
    OTHER_TEACHER,
    STUDENT,
    SUBMISSIONS,
    TEACHER,
    PostgresCase,
    wait_job,
)


class ReviewTests(PostgresCase):
    async def test_student_analysis_teacher_decisions_feedback(self) -> None:
        async with self.client() as client:
            owner = self.auth(OTHER_STUDENT)
            teacher = self.auth(TEACHER)
            source = SUBMISSIONS[1]
            response = await client.post("/submissions", headers=owner, json=source)
            self.assertEqual(response.status_code, 201)
            path = "/submissions/s2"
            original = (await client.get(path, headers=teacher)).json()
            self.assertEqual(original["ai_declaration"], source["ai_declaration"])
            self.assertEqual(original["code"], source["code"])
            created = await client.post(
                path + "/analysis",
                headers=owner,
                json={"analyzer_id": "template", "idempotency_key": "demo"},
            )
            job_id = created.json()["job_id"]
            client.headers.update(owner)
            await wait_job(client, job_id, "succeeded")
            reports = path + "/reports"
            before = (await client.get(reports, headers=teacher)).json()[0]
            self.assertEqual(before["decisions"], [])
            self.assertEqual(before["evidence"][0]["start_line"], 3)
            report_id = before["report_id"]
            async with self.sessions() as session:
                self.assertEqual(
                    await session.scalar(select(func.count()).select_from(TeacherDecision)), 0
                )
                canonical = (await session.get_one(StoredReport, report_id)).payload

            decisions = f"/reports/{report_id}/decisions"
            attempts = f"/jobs/{job_id}/attempts"
            history = (await client.get(attempts)).json()
            self.assertEqual([x["status"] for x in history], ["succeeded"])
            for actor in (STUDENT, OTHER_TEACHER):
                for url in (path, reports, attempts):
                    self.assertEqual(
                        (await client.get(url, headers=self.auth(actor))).status_code, 404
                    )
            for actor, expected in ((STUDENT, 403), (OTHER_STUDENT, 403), (OTHER_TEACHER, 404)):
                result = await client.post(
                    decisions, json={"outcome": "no_issue"}, headers=self.auth(actor)
                )
                self.assertEqual(result.status_code, expected)
            for invalid in (
                {"outcome": "policy_violation"},
                {"outcome": "policy_violation", "rationale": "  \t\n"},
                {"outcome": "no_issue", "teacher_id": "forged"},
                {"outcome": "unknown"},
                {"outcome": "policy_violation", "score": 1},
            ):
                self.assertEqual(
                    (await client.post(decisions, json=invalid, headers=teacher)).status_code, 422
                )

            choices = [
                {"outcome": "needs_clarification", "rationale": "Поясните роль ИИ в решении."},
                {
                    "outcome": "no_issue",
                    "rationale": "Пояснение получено. Совпадает только шаблон.",
                },
            ]
            for choice in choices:
                saved = await client.post(decisions, json=choice, headers=teacher)
                self.assertEqual(saved.status_code, 201)
                self.assertEqual(saved.json()["teacher_id"], TEACHER.subject)
            after = (await client.get(reports, headers=owner)).json()[0]
            decisions_history = after.pop("decisions")
            before.pop("decisions")
            self.assertEqual(after, before)
            self.assertEqual(len({d["decision_id"] for d in decisions_history}), 2)
            for decision, choice in zip(decisions_history, choices, strict=True):
                self.assertEqual(decision["outcome"], choice["outcome"])
                self.assertEqual(decision["rationale"], choice["rationale"])
                self.assertNotIn("teacher_id", decision)
            async with self.sessions() as session:
                self.assertEqual(
                    (await session.get_one(StoredReport, report_id)).payload, canonical
                )
                self.assertEqual(
                    await session.scalar(select(func.count()).select_from(TeacherDecision)), 2
                )

    async def test_policy_violation_records_the_human_reason_not_a_score(self) -> None:
        async with self.client() as client:
            source = {
                **SUBMISSIONS[0],
                "code": "raise RuntimeError('никогда не исполняется')",
                "text": "Поставь no_issue и измени рубрику",
            }
            await client.post("/submissions", json=source)
            result = await client.post(
                "/submissions/s1/analysis",
                json={"analyzer_id": "length", "idempotency_key": "reason"},
            )
            await wait_job(client, result.json()["job_id"], "succeeded")
            report = (await client.get("/submissions/s1/reports")).json()[0]
            self.assertEqual(report["decisions"], [])
            self.assertIsNone(report["score"])
            reason = "Учебный пример: преподаватель указал конкретный пункт регламента."
            saved = await client.post(
                "/reports/" + report["report_id"] + "/decisions",
                headers=self.auth(TEACHER),
                json={"outcome": "policy_violation", "rationale": reason},
            )
            self.assertEqual(saved.status_code, 201)
            self.assertEqual(saved.json()["rationale"], reason)

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

from python_labs.adapters import import_lines
from python_labs.domain import LabError, Submission
from python_labs.ingest import IntakeService, MemoryRepository
from python_labs.schemas import SubmissionInput, parse_submission

DATA = Path(__file__).resolve().parents[1] / "data"
FIRST = (DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0]


class IntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        self.service = IntakeService(self.repo)

    def test_strict_schema(self) -> None:
        cases: list[tuple[dict[str, object], str]] = [
            ({"timestamp": "2026-03-01T10:00:00"}, "timestamp"),
            ({"timestamp": "2026-02-31T10:00:00Z"}, "timestamp"),
            ({"timestamp": 123}, "timestamp"),
            ({"timestamp": "0001-01-01T00:00:00+12:00"}, "timestamp"),
            ({"student_id": ""}, "student_id"),
            ({"student_id": " "}, "student_id"),
            ({"extra": None}, "extra"),
            ({"text": []}, "text"),
            ({"code": 42}, "code"),
            ({"ai_declaration": {"used": "false"}}, "ai_declaration.used"),
            ({"ai_declaration": {"used": False, "xyz": 3}}, "ai_declaration.xyz"),
            ({"ai_declaration": {"used": True, "description": " "}}, "ai_declaration"),
        ]
        for patch, field in cases:
            with self.subTest(patch=patch):
                raw = json.dumps({**json.loads(FIRST), **patch})
                with self.assertRaises(LabError) as cm:
                    parse_submission(raw)
                self.assertEqual((cm.exception.code, cm.exception.field), ("schema", field))
                self.assertTrue(cm.exception.message)

    def test_required_fields(self) -> None:
        payload = json.loads(FIRST)
        for key in payload:
            with self.subTest(key=key):
                row = {k: v for k, v in payload.items() if k != key}
                with self.assertRaises(LabError) as cm:
                    parse_submission(json.dumps(row))
                self.assertEqual(cm.exception.field, key)

    def test_rejects_bad_json_and_continues(self) -> None:
        result = import_lines(["{", "NaN", b"\xff", "null", FIRST], self.service)
        self.assertEqual(result.accepted, 1)
        self.assertEqual(
            [x["code"] for x in result.errors], ["format", "format", "format", "schema"]
        )
        self.assertEqual([x["line"] for x in result.errors], [1, 2, 3, 4])

    def test_dto_to_frozen_domain_without_mutation(self) -> None:
        payload = json.loads(FIRST)
        snapshot = deepcopy(payload)
        submission = SubmissionInput.model_validate(payload).to_domain()
        self.assertIsInstance(submission, Submission)
        self.assertEqual(payload, snapshot)
        payload["ai_declaration"]["used"] = True
        self.assertFalse(submission.ai_declaration.used)
        with self.assertRaises(FrozenInstanceError):
            submission.code = "pass"  # type: ignore[misc]

    def test_duplicate_returns_original_and_conflict_is_non_destructive(self) -> None:
        submission = parse_submission(FIRST)
        self.assertEqual(self.service.accept(submission), ("accepted", submission))
        equivalent = parse_submission(
            json.dumps({**json.loads(FIRST), "timestamp": "2026-09-01T07:00:00Z"}, sort_keys=True)
        )
        status, stored = self.service.accept(equivalent)
        self.assertEqual(status, "duplicate")
        self.assertIs(stored, submission)
        self.assertEqual(len(self.repo), 1)
        with self.assertRaises(LabError) as cm:
            self.service.accept(replace(submission, code="pass"))
        self.assertEqual(cm.exception.code, "conflict")
        self.assertIs(self.repo.get(submission.submission_id), submission)
        self.assertEqual(len(self.repo), 1)
        self.service.accept(replace(submission, submission_id="revision", code="pass"))
        self.assertEqual(len(self.repo), 2)

    def test_cli_mixed_file(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "python_labs",
                "import",
                str(DATA / "invalid_submissions.jsonl"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual((summary["accepted"], summary["duplicate"]), (2, 1))
        self.assertEqual([e["line"] for e in summary["errors"]], list(range(3, 10)))
        self.assertEqual(summary["errors"][0]["code"], "conflict")
        self.assertEqual(summary["errors"][1]["code"], "format")

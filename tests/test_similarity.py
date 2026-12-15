import json
import unittest
from dataclasses import replace
from pathlib import Path

from python_labs.application import build_app
from python_labs.domain import LabError
from python_labs.schemas import parse_submission
from python_labs.similarity.catalog import ScanCatalog, load_corpus
from python_labs.similarity.features import FeatureCache
from python_labs.similarity.service import ComparisonService, compare
from python_labs.sources import JsonlSource, MemorySource

DATA = Path(__file__).resolve().parents[1] / "data"
CORPUS = DATA / "corpus"


class SimilarityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assignments = build_app(CORPUS / "assignments.json").assignments
        self.catalog = ScanCatalog()
        result = load_corpus(
            JsonlSource(CORPUS / "submissions.jsonl"), self.assignments, self.catalog
        )
        self.assertFalse(result.errors)
        self.search = ComparisonService(self.catalog)
        self.first = self.catalog.get("even-a-base")

    def test_exact_formatting_renaming_and_independent(self) -> None:
        for sid in ("even-a-copy", "even-a-format"):
            report = compare(self.first, self.catalog.get(sid), threshold=1)
            self.assertEqual(report.score, 1)
            self.assertTrue(report.review_required)
            self.assertEqual(report.left_template, (1,))
        for sid in ("even-a-rename", "even-c-base"):
            other = self.catalog.get(sid)
            report = compare(self.first, other)
            self.assertNotEqual(report.score, 1)
            self.assertEqual(report.score, compare(other, self.first).score)

    def test_hand_checked_jaccard_keeps_distinct_grams(self) -> None:
        a = parse_submission((DATA / "submissions.jsonl").read_bytes().splitlines()[0])
        b = replace(a, student_id="user2", submission_id="other")
        cache = FeatureCache()
        assignment = self.assignments["even"]
        left = cache.extract(replace(a, code="x = 1\nx = 1\n"), assignment)
        right = cache.extract(replace(b, code="x = 1\n"), assignment)
        self.assertEqual(len(left.positions), 3)
        self.assertEqual(compare(left, right).score, 1 / 3)
        self.assertEqual(compare(left, right).shared_grams, 1)

    def test_original_line_ranges_for_every_labelled_pair(self) -> None:
        rows = [
            json.loads(line) for line in (CORPUS / "submissions.jsonl").read_bytes().splitlines()
        ]
        counts = {row["submission_id"]: len(row["code"].splitlines()) for row in rows}
        for line in (CORPUS / "pairs.jsonl").read_bytes().splitlines():
            pair = json.loads(line)
            left, right = self.catalog.get(pair["left_id"]), self.catalog.get(pair["right_id"])
            report = compare(left, right)
            if report.shared_grams:
                self.assertTrue(report.evidence)
            for match in report.evidence:
                for span, sid in ((match.left, report.left_id), (match.right, report.right_id)):
                    self.assertTrue(1 <= span.start_line <= span.end_line <= counts[sid])
        formatted = compare(self.first, self.catalog.get("even-a-format"))
        self.assertEqual(formatted.evidence[0].left.start_line, 2)
        self.assertEqual(formatted.evidence[0].right.start_line, 4)

    def test_undefined_for_empty_union_or_syntax_error(self) -> None:
        row = parse_submission((DATA / "submissions.jsonl").read_bytes().splitlines()[0])
        assignment = self.assignments["even"]
        cache = FeatureCache()
        empty = cache.extract(replace(row, code=""), assignment)
        other = replace(row, student_id="user2", submission_id="other")
        template = cache.extract(replace(other, code="def solve(values):\n    pass"), assignment)
        report = compare(empty, template, threshold=0.1)
        self.assertIsNone(report.score)
        self.assertFalse(report.review_required)
        self.assertEqual(report.right_template, (1,))
        self.assertFalse(report.evidence)
        self.assertIn("Недостаточно данных", report.explanation)
        nonempty = cache.extract(other, assignment)
        self.assertEqual(compare(empty, nonempty).score, 0)
        broken = self.catalog.get("incomplete-tune-base")
        error = compare(broken, self.catalog.get("total-a-base"))
        self.assertIsNone(error.score)
        self.assertIn("SyntaxError", error.explanation)
        self.assertIn("строка 2", error.explanation)
        self.assertTrue(self.search.top_k(broken.submission_id, 3).processing_error)

    def test_assignment_student_and_version_boundaries(self) -> None:
        for forbidden in ("even-a-base", "even-a-revision", "total-a-base"):
            with self.assertRaises(LabError) as cm:
                compare(self.first, self.catalog.get(forbidden))
            self.assertEqual(cm.exception.code, "excluded")
        result = self.search.top_k("even-a-base", 100, assignment_id="even")
        ids = [r.right_id for r in result.matches]
        self.assertNotIn("even-a-base", ids)
        self.assertNotIn("even-a-revision", ids)
        self.assertTrue(all(sid.startswith("even-") for sid in ids))
        self.assertIn("even-d-base", ids)
        self.assertIn("even-d-revision", ids)
        self.assertEqual(ids[:2], ["even-a-copy", "even-a-format"])
        self.assertEqual(self.search.top_k("even-a-base", 2).matches, result.matches[:2])
        for bad in (0, -1):
            with self.assertRaises(LabError):
                self.search.top_k("even-a-base", bad)
        with self.assertRaises(LabError):
            self.search.top_k("even-a-base", 2, assignment_id="total")

    def test_import_continues_after_corrupt_lines_and_conflicts(self) -> None:
        data = (DATA / "invalid_submissions.jsonl").read_bytes()
        result = load_corpus(MemorySource(data), self.assignments, self.catalog)
        self.assertEqual((result.accepted, result.duplicate), (2, 1))
        self.assertEqual(result.errors[0]["code"], "conflict")
        self.assertEqual(result.errors[1]["code"], "format")
        self.assertEqual(self.catalog.get("s1").template_lines, (1,))

    def test_template_change_invalidates_features(self) -> None:
        row = parse_submission((DATA / "submissions.jsonl").read_bytes().splitlines()[0])
        assignment = self.assignments["even"]
        cache = FeatureCache()
        old = cache.extract(row, assignment)
        self.assertIs(cache.extract(row, assignment), old)
        new = cache.extract(row, replace(assignment, template=""))
        self.assertNotEqual(new.config_hash, old.config_hash)
        self.assertNotEqual(new.positions, old.positions)
        self.assertEqual(new.template_lines, ())

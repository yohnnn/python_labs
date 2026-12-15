import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from python_labs.analysis import Context
from python_labs.analyzers import LengthAnalyzer
from python_labs.application import build_app
from python_labs.domain import AIDeclaration, AnalysisReport, Evidence, LabError, Submission
from python_labs.sources import JsonlSource, MemorySource, Source

DATA = Path(__file__).resolve().parents[1] / "data"
CONFIG = DATA / "assignments.json"
INPUT = DATA / "submissions.jsonl"


class BrokenAnalyzer:
    analyzer_id = "broken"
    analyzer_version = "1"

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        raise RuntimeError("внутренние детали")


class InvalidEvidenceAnalyzer(LengthAnalyzer):
    analyzer_id = "bad-range"

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        report = super().analyze(submission, context)
        return replace(report, evidence=(Evidence("code", 1, 9999),))


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sources: tuple[Source, ...] = (JsonlSource(INPUT), MemorySource(INPUT.read_bytes()))
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Path(tmp.name) / "assignments.json"

    def config(self, **updates: object) -> Path:
        value = {**json.loads(CONFIG.read_bytes()), **updates}
        self.settings.write_text(json.dumps(value), encoding="utf-8")
        return self.settings

    def test_source_and_analyzer_contracts(self) -> None:
        for source in self.sources:
            app = build_app(CONFIG)
            self.assertEqual(app.receive(source).accepted, 3)
            self.assertEqual(app.receive(source).duplicate, 3)
            self.assertEqual(len(app.repository), 3)
            for submission in app.repository:
                snapshot = submission.submission_hash
                for name in app.analysis.names:
                    with self.subTest(source=type(source).__name__, analyzer=name):
                        report = app.analyze(name, submission)
                        self.assertEqual(report.submission_id, submission.submission_id)
                        self.assertEqual(report.analyzer_id, name)
                        self.assertTrue(report.analyzer_version)
                        self.assertTrue(report.explanation)
                        self.assertEqual(len(report.config_hash), 64)
                        self.assertEqual(submission.submission_hash, snapshot)
                        self.assertEqual(report, app.analyze(name, submission))
                        for span in report.evidence:
                            lines = getattr(submission, span.source).splitlines()
                            self.assertTrue(1 <= span.start_line <= span.end_line <= len(lines))

    def test_closes_on_early_exit_and_error(self) -> None:
        for source in self.sources:
            with self.subTest(source=type(source).__name__):
                with source.open() as stream:
                    self.assertTrue(next(stream))
                self.assertTrue(stream.closed)
                with self.assertRaises(RuntimeError), source.open() as stream:
                    next(stream)
                    raise RuntimeError("прервано")
                self.assertTrue(stream.closed)

    def test_counts_only_nonblank_lines_and_reports_original_positions(self) -> None:
        app = build_app(CONFIG)
        app.receive(self.sources[0])
        first, second, _ = app.repository
        length = app.analyze("length", first)
        self.assertIsNone(length.score)
        self.assertEqual(length.kind, "rubric_feedback")
        self.assertIn("текста: 2; кода: 2", length.explanation)
        report = app.analyze("template", second)
        self.assertEqual(report.evidence, (Evidence("code", 3, 3),))
        self.assertEqual(report.kind, "similarity")
        self.assertFalse(report.review_required)
        self.assertIn("разрешённое", report.explanation)
        self.assertEqual(report.score, 1 / 7)
        indented = replace(first, code=" def solve(values):")
        self.assertEqual(app.analyze("template", indented).score, 0)
        self.assertIsNone(app.analyze("template", replace(first, code=" \n")).score)

    def test_third_analyzer_is_enabled_by_config_only(self) -> None:
        app = build_app(self.config(analyzers=["length", "template", "ai-declaration"]))
        app.receive(self.sources[0])
        submission = next(iter(app.repository))
        self.assertFalse(app.analyze("ai-declaration", submission).review_required)
        legacy = replace(submission, ai_declaration=AIDeclaration(True, " "))
        self.assertTrue(app.analyze("ai-declaration", legacy).review_required)
        other = build_app(CONFIG)
        self.assertEqual(len(other.repository), 0)
        self.assertNotIn("ai-declaration", other.analysis.names)

    def test_plugin_failure_does_not_break_other_analyzers(self) -> None:
        app = build_app(
            self.config(analyzers=["broken", "bad-range", "length"]),
            plugins={"broken": BrokenAnalyzer, "bad-range": InvalidEvidenceAnalyzer},
        )
        app.receive(self.sources[0])
        submission = next(iter(app.repository))
        for name in ("broken", "bad-range"):
            with self.assertRaises(LabError) as cm:
                app.analyze(name, submission)
            self.assertEqual(cm.exception.code, "analyzer")
            self.assertNotIn("внутренние детали", cm.exception.message)
            self.assertEqual(app.analyze("length", submission).analyzer_id, "length")

    def test_no_submission_code_execution(self) -> None:
        app = build_app(CONFIG)
        row = json.loads(INPUT.read_bytes().splitlines()[0])
        marker = self.settings.with_name("forbidden.txt")
        row["code"] = f"open({str(marker)!r}, 'w').close()"
        app.receive(MemorySource(json.dumps(row).encode()))
        for name in app.analysis.names:
            app.analyze(name, next(iter(app.repository)))
        self.assertFalse(marker.exists())

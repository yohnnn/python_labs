import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from python_labs.analysis import AnalysisService, Context
from python_labs.application import build_app
from python_labs.domain import LabError
from python_labs.schemas import parse_submission
from python_labs.similarity.analyzer import SimilarityAnalyzer
from python_labs.similarity.catalog import IndexedCatalog, ScanCatalog, load_corpus
from python_labs.similarity.features import FeatureCache
from python_labs.similarity.service import ComparisonService, compare
from python_labs.sources import JsonlSource

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "corpus"


class IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = build_app(DATA / "assignments.json")
        self.assignment = self.app.assignments["even"]
        self.index = IndexedCatalog()
        self.cache = FeatureCache()
        self.search = ComparisonService(self.index)
        with (DATA / "submissions.jsonl").open("rb") as file:
            self.a = parse_submission(next(file))
            self.b = parse_submission(next(file))

    def test_batch_index_duplicate_and_conflict(self) -> None:
        a = self.cache.extract(self.a, self.assignment)
        b = self.cache.extract(self.b, self.assignment)
        self.index.add(a)
        self.assertTrue(self.index.add(b))
        self.assertFalse(self.index.add(b))
        changed = self.cache.extract(replace(self.b, code="pass"), self.assignment)
        with self.assertRaises(LabError) as cm:
            self.index.add(changed)
        self.assertEqual(cm.exception.code, "conflict")
        self.assertEqual(len(self.index), 2)
        result = self.search.top_k(a.submission_id, 3)
        self.assertEqual(result.comparisons, 1)
        self.assertEqual(result.matches[0].score, 1)
        self.assertIs(self.index.get(self.b.submission_id), b)
        self.assertEqual(result.index_version, IndexedCatalog.version)

    def test_short_exact_copy_not_lost_by_index(self) -> None:
        for record in (self.a, self.b):
            row = replace(record, code="def solve(values):\n    return []")
            feature = self.cache.extract(row, self.assignment)
            self.assertEqual(len(feature.positions), 1)
            self.index.add(feature)
        self.assertEqual(self.search.top_k(self.a.submission_id, 1).matches[0].score, 1)

    def test_snapshot_rejects_append_after_search(self) -> None:
        item = self.cache.extract(self.a, self.assignment)
        self.index.add(item)
        self.search.top_k(item.submission_id, 1)
        with self.assertRaises(RuntimeError):
            self.index.add(self.cache.extract(self.b, self.assignment))

    def test_normalization_and_symmetry(self) -> None:
        source = JsonlSource(DATA / "submissions.jsonl")
        load_corpus(source, self.app.assignments, self.index, method="normalized")
        a, b = self.index.get("even-a-base"), self.index.get("even-a-rename")
        self.assertEqual(compare(a, b).score, 1)
        self.assertEqual(compare(a, b).analyzer_id, "normalized")
        self.assertEqual(compare(a, b).evidence[0].left.start_line, 2)
        full = ScanCatalog()
        load_corpus(source, self.app.assignments, full, method="normalized")
        with (DATA / "origins.jsonl").open(encoding="utf-8") as file:
            for line in file:
                sid = json.loads(line)["submission_id"]
                query = full.get(sid)
                for other in full.candidates(query):
                    if query.student_id == other.student_id:
                        continue
                    score = compare(query, other).score
                    self.assertEqual(score, compare(other, query).score)
                    self.assertTrue(score is None or 0 <= score <= 1)
                result = self.search.top_k(sid, 5)
                for match in result.matches:
                    expected = compare(query, full.get(match.right_id))
                    self.assertEqual(match, expected)

    def test_interoperability_with_lab_one(self) -> None:
        self.index.add(self.cache.extract(self.a, self.assignment))
        self.index.add(self.cache.extract(self.b, self.assignment))
        ctx = Context(self.assignment, self.app.repository)
        adapter = SimilarityAnalyzer(self.index, 0.9)
        service = AnalysisService({"similarity": adapter})
        report = service.analyze("similarity", self.a, ctx)
        self.assertEqual(report.score, 1)
        self.assertTrue(report.review_required)
        self.assertEqual(report.evidence[0].start_line, 2)
        self.assertIn(self.b.submission_id, report.explanation)
        with self.assertRaises(LabError) as cm:
            adapter.analyze(replace(self.a, code="pass"), ctx)
        self.assertEqual(cm.exception.code, "stale_index")

    def test_cli_with_changed_template(self) -> None:
        config = json.loads((DATA / "assignments.json").read_bytes())
        cli = [
            sys.executable,
            "-m",
            "python_labs",
            "compare",
            str(DATA / "submissions.jsonl"),
            "scale-a-base",
            "--with",
            "scale-b-base",
            "--threshold",
            "0.16",
            "--config",
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "assignments.json"
            original = json.loads(subprocess.check_output([*cli, str(DATA / "assignments.json")]))
            for row in config["assignments"]:
                if row["assignment_id"] == "scale":
                    row["template"] = ""
            path.write_text(json.dumps(config), encoding="utf-8")
            changed = json.loads(subprocess.check_output([*cli, str(path)]))
            a, b = original["result"], changed["result"]
            self.assertNotEqual(a["config_hash"], b["config_hash"])
            self.assertFalse(a["review_required"])
            self.assertTrue(b["review_required"])
            self.assertEqual(a["score"], 0)
            self.assertGreater(b["score"], 0.16)

    def test_artifacts_are_reproducible(self) -> None:
        with TemporaryDirectory() as directory:
            subprocess.run(
                [sys.executable, str(ROOT / "experiments/evaluate.py"), "--out", directory],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            for name in ("quality.json", "pairs.jsonl"):
                generated = (Path(directory) / name).read_text(encoding="utf-8")
                saved = (ROOT / "reports" / name).read_text(encoding="utf-8")
                self.assertEqual(generated, saved)

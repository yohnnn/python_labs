import json
import unittest
from pathlib import Path

from python_labs.schemas import parse_submission

CORPUS = Path(__file__).resolve().parents[1] / "data" / "corpus"


class CorpusTests(unittest.TestCase):
    def test_pairs_have_provenance_and_no_family_leakage(self) -> None:
        submissions = [
            parse_submission(line)
            for line in (CORPUS / "submissions.jsonl").read_bytes().splitlines()
        ]
        rows = {s.submission_id: s for s in submissions}
        self.assertGreaterEqual(len(rows), 30)
        self.assertEqual(len(rows), len(submissions))
        meta = [json.loads(line) for line in (CORPUS / "origins.jsonl").read_bytes().splitlines()]
        origins = {x["submission_id"]: x for x in meta}
        self.assertEqual(len(rows), len(meta))
        self.assertEqual(rows.keys(), origins.keys())
        families: dict[str, set[str]] = {"tune": set(), "eval": set()}
        bodies: dict[str, set[str]] = {"tune": set(), "eval": set()}
        for sid, source in origins.items():
            family, split = source["family_id"], source["split"]
            self.assertEqual(rows[sid].assignment_id, source["assignment_id"])
            families[split].add(family)
            bodies[split].add(rows[sid].code)
            if source["derived_from"] is not None:
                self.assertEqual(family, origins[source["derived_from"]]["family_id"])
        self.assertTrue(all(families.values()))
        self.assertTrue(families["tune"].isdisjoint(families["eval"]))
        self.assertTrue(bodies["tune"].isdisjoint(bodies["eval"]))

        pairs = [json.loads(line) for line in (CORPUS / "pairs.jsonl").read_bytes().splitlines()]
        self.assertGreaterEqual(len(pairs), 40)
        self.assertGreaterEqual(sum(p["template_only"] for p in pairs), 5)
        seen: set[frozenset[str]] = set()
        for pair in pairs:
            a, b = pair["left_id"], pair["right_id"]
            self.assertNotEqual(rows[a].student_id, rows[b].student_id)
            self.assertNotIn(frozenset((a, b)), seen)
            seen.add(frozenset((a, b)))
            for sid in (a, b):
                self.assertEqual(origins[sid]["split"], pair["split"])
                self.assertEqual(rows[sid].assignment_id, pair["assignment_id"])
            self.assertEqual(
                pair["derivation_relation"], origins[a]["family_id"] == origins[b]["family_id"]
            )
            if pair["template_only"]:
                self.assertFalse(pair["derivation_relation"])

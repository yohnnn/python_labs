"""Независимая настройка порога и оценка на синтетических семействах."""

import argparse
import hashlib
import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TextIO

from python_labs.application import build_app
from python_labs.schemas import parse_submission
from python_labs.similarity.catalog import IndexedCatalog, ScanCatalog
from python_labs.similarity.features import VERSION, FeatureCache, Method
from python_labs.similarity.service import PairReport, compare

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "corpus"
METHODS: tuple[Method, ...] = ("token", "normalized")


@dataclass(frozen=True)
class Label:
    assignment_id: str
    split: str
    left_id: str
    right_id: str
    derivation_relation: bool
    template_only: bool


@dataclass(frozen=True)
class Observation:
    label: Label
    report: PairReport
    retained: bool


@dataclass(frozen=True)
class Metrics:
    tp: int
    fp: int
    fn: int
    tn: int
    undefined: int
    undefined_rate: float
    precision: float
    recall: float
    f1: float


def metrics(rows: list[Observation], threshold: float, *, indexed: bool = False) -> Metrics:
    tp = fp = fn = tn = undefined = 0
    for row in rows:
        score = row.report.score
        if score is None:
            undefined += 1
            continue
        positive = score >= threshold and (not indexed or row.retained)
        if row.label.derivation_relation:
            if positive:
                tp += 1
            else:
                fn += 1
        elif positive:
            fp += 1
        else:
            tn += 1
    return Metrics(
        tp,
        fp,
        fn,
        tn,
        undefined,
        undefined / len(rows),
        tp / (tp + fp) if tp + fp else 0,
        tp / (tp + fn) if tp + fn else 0,
        2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 0,
    )


def choose_threshold(tune: list[Observation]) -> float:
    if not tune or any(row.label.split != "tune" for row in tune):
        raise ValueError("Настраивать порог разрешено только на непустом tune.")
    # При равенстве F1 выбираем наибольший порог, не заглядывая в eval.
    grid = (i / 100 for i in range(1, 101))
    return max(grid, key=lambda threshold: (metrics(tune, threshold).f1, threshold))


def read_jsonl(path: Path) -> Iterator[dict[str, str]]:
    with path.open(encoding="utf-8") as file:
        for line in file:
            yield json.loads(line)


def observations(method: Method) -> dict[str, list[Observation]]:
    app = build_app(DATA / "assignments.json")
    origins = {x["submission_id"]: x for x in read_jsonl(DATA / "origins.jsonl")}
    family_split: dict[str, str] = {}
    for origin in origins.values():
        previous = family_split.setdefault(origin["family_id"], origin["split"])
        if previous != origin["split"]:
            raise ValueError("Утечка семейства между tune и eval.")

    indexes = {"tune": IndexedCatalog(), "eval": IndexedCatalog()}
    cache = FeatureCache()
    with (DATA / "submissions.jsonl").open("rb") as file:
        for raw in file:
            submission = parse_submission(raw)
            split = origins[submission.submission_id]["split"]
            assignment = app.assignments[submission.assignment_id]
            indexes[split].add(cache.extract(submission, assignment, method))

    result: dict[str, list[Observation]] = {"tune": [], "eval": []}
    with (DATA / "pairs.jsonl").open(encoding="utf-8") as file:
        for line in file:
            label = Label(**json.loads(line))
            catalog = indexes[label.split]
            a, b = catalog.get(label.left_id), catalog.get(label.right_id)
            if a.assignment_id != label.assignment_id:
                raise ValueError("У пары указано неверное задание.")
            # Для метрик вычисляем также эталонный score отброшенных кандидатов.
            retained = any(x.submission_id == b.submission_id for x in catalog.candidates(a))
            result[label.split].append(Observation(label, compare(a, b), retained))
    return result


def evaluate(method: Method, output: TextIO) -> dict[str, object]:
    sets = observations(method)
    threshold = choose_threshold(sets["tune"])
    eval_rows = sets["eval"]
    for rows in sets.values():
        for row in rows:
            score = row.report.score
            tagged = replace(
                row.report,
                threshold=threshold,
                review_required=score is not None and score >= threshold,
            )
            record = {
                **asdict(row.label),
                **asdict(tagged),
                "index_retained": row.retained,
                "index_review_required": tagged.review_required and row.retained,
            }
            print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), file=output)

    return {
        "threshold": threshold,
        "tune_count": len(sets["tune"]),
        "eval_count": len(eval_rows),
        "tune": asdict(metrics(sets["tune"], threshold)),
        "eval_scan": asdict(metrics(eval_rows, threshold)),
        "eval_index": asdict(metrics(eval_rows, threshold, indexed=True)),
        "eval_template_pairs": sum(x.label.template_only for x in eval_rows),
    }


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "reports")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    inputs = ["submissions.jsonl", "origins.jsonl", "pairs.jsonl", "assignments.json"]
    with (args.out / "pairs.jsonl").open("w", encoding="utf-8") as file:
        methods = {method: evaluate(method, file) for method in METHODS}
    document = {
        "analyzer_version": VERSION,
        "strategies": [ScanCatalog.version, IndexedCatalog.version],
        "threshold_selection": "max F1 on tune, step 0.01 in [0.01, 1]; prefer higher on tie",
        "sha256": {name: checksum(DATA / name) for name in inputs},
        "methods": methods,
    }
    text = json.dumps(document, indent=2)
    (args.out / "quality.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

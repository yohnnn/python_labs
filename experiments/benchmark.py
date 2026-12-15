"""Последовательная нагрузка: JSONL → индекс → одинаковые запросы top-k."""

import argparse
import gc
import json
import os
import platform
import random
import statistics
import tempfile
import tracemalloc
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from python_labs.application import build_app
from python_labs.similarity.catalog import IndexedCatalog, ScanCatalog, load_corpus
from python_labs.similarity.service import ComparisonService
from python_labs.sources import JsonlSource

ROOT = Path(__file__).resolve().parents[1]
SEED = 2026
K = 5
N_QUERIES = 24
REPEATS = 3

# Разные способы записи и короткие заглушки. Это не выборка для оценки качества.
BODIES = {
    "even": (
        "return [{v} for {v} in values if {v} % 2 == 0]",
        "return list(filter(lambda {v}: not {v} & 1, values))",
        "{a} = []\n    for {v} in values:\n        if not {v} % 2:\n            {a}.append({v})\n    return {a}",
        "return list({v} for {v} in values if not {v} % 2)",
        "return []",
    ),
    "total": (
        "{a} = 0\n    for {v} in values:\n        {a} += {v}\n    return {a}",
        "{a} = sum(values)\n    return {a}",
        "return sum({v} for {v} in values)",
        "return sum(map(lambda {v}: {v}, values))",
        "return +0",
    ),
}


def generate(path: Path, size: int) -> list[str]:
    rng = random.Random(SEED)
    with path.open("w", encoding="utf-8") as file:
        for i in range(size):
            assignment = "even" if i % 2 == 0 else "total"
            name = "solve" if assignment == "even" else "total"
            suffix = rng.randrange(200)
            body = rng.choice(BODIES[assignment]).format(v=f"n{suffix}", a=f"acc{suffix}")
            row = {
                "submission_id": f"load-{i}",
                "student_id": f"user-{i}",
                "assignment_id": assignment,
                "timestamp": "2026-09-01T10:00:00Z",
                "text": "",
                "code": f"def {name}(values):\n    {body}\n",
                "ai_declaration": {"used": False},
            }
            print(json.dumps(row, separators=(",", ":")), file=file)
    return [f"load-{i}" for i in rng.sample(range(size), N_QUERIES)]


@dataclass(frozen=True)
class Measurement:
    build_ms: float
    queries_ms: float
    wall_ms: float
    peak_mib: float
    comparisons: int


def run(
    path: Path, size: int, queries: list[str], catalog_type: type[ScanCatalog]
) -> tuple[Measurement, set[tuple[str, str]]]:
    app = build_app(ROOT / "data/assignments.json")
    gc.collect()
    tracemalloc.start()
    try:
        start = perf_counter()
        catalog = catalog_type()
        summary = load_corpus(JsonlSource(path), app.assignments, catalog)
        if summary.accepted != size or summary.errors:
            raise RuntimeError(summary)
        if isinstance(catalog, IndexedCatalog):
            catalog.build()
        service = ComparisonService(catalog)
        ready = perf_counter()
        comparisons = 0
        hits: set[tuple[str, str]] = set()
        for query in queries:
            result = service.top_k(query, K)
            comparisons += result.comparisons
            hits.update((query, pair.right_id) for pair in result.matches)
        finish = perf_counter()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return Measurement(
        (ready - start) * 1000,
        (finish - ready) * 1000,
        (finish - start) * 1000,
        peak / 2**20,
        comparisons,
    ), hits


def summarize(runs: list[Measurement]) -> dict[str, float]:
    return {
        name: round(statistics.median(getattr(x, name) for x in runs), 4)
        for name in Measurement.__annotations__
    }


def experiment(path: Path, size: int) -> dict[str, object]:
    queries = generate(path, size)
    catalog_types = [ScanCatalog, IndexedCatalog]
    samples: dict[str, list[Measurement]] = {cls.version: [] for cls in catalog_types}
    recovered = []
    for repeat in range(REPEATS):
        hits = {}
        # Меняем порядок, чтобы не отдавать одному методу всегда первый запуск.
        for cls in catalog_types if repeat % 2 == 0 else reversed(catalog_types):
            measurement, found = run(path, size, queries, cls)
            samples[cls.version].append(measurement)
            hits[cls.version] = found
        reference, selected = hits[ScanCatalog.version], hits[IndexedCatalog.version]
        recovered.append(len(reference & selected) / len(reference))
    scan, index = (summarize(samples[cls.version]) for cls in catalog_types)
    return {
        "size": size,
        "queries": queries,
        "medians": {ScanCatalog.version: scan, IndexedCatalog.version: index},
        "speedup_search": round(scan["queries_ms"] / index["queries_ms"], 4),
        "speedup_end_to_end": round(scan["wall_ms"] / index["wall_ms"], 4),
        "candidate_recall_at_k": round(statistics.median(recovered), 6),
        "lost_candidates_at_k": round(1 - statistics.median(recovered), 6),
        "recall_per_run": recovered,
        "trials": {key: [asdict(x) for x in runs] for key, runs in samples.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "benchmark.json")
    args = parser.parse_args()
    sizes = [100, 1000, 5000]
    results = []
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "load.jsonl"
        for size in sizes:
            row = experiment(path, size)
            results.append(row)
            print(size, row["medians"], row["candidate_recall_at_k"], flush=True)
    metadata = {
        "python": platform.python_version(),
        "os": platform.system(),
        "arch": platform.machine(),
        "cpu_count": os.cpu_count(),
        "pydantic": version("pydantic"),
        "seed": SEED,
        "hash_seed": os.getenv("PYTHONHASHSEED", "random"),
        "queries": N_QUERIES,
        "k": K,
        "repeats": REPEATS,
        "method": "token",
        "timer": "perf_counter",
        "memory": "tracemalloc peak, MiB",
    }
    args.out.write_text(
        json.dumps({"environment": metadata, "results": results}, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()

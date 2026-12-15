"""Один набор входов, два лимита исполнения, два профиля нагрузки."""

import asyncio
import json
import platform
import statistics
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from python_labs.application import build_app
from python_labs.backend.analysis import Offload, Work
from python_labs.backend.executor import Lease, Outcome, Status, WorkerPool
from python_labs.schemas import parse_submission

ROOT = Path(__file__).resolve().parents[1]
COUNT = 20
REPEATS = 5


class Batch:
    def __init__(self) -> None:
        self.tasks = iter(Lease(str(i), 1) for i in range(COUNT))
        self.done = asyncio.Event()
        self.results: dict[str, Outcome] = {}

    async def claim(self) -> Lease | None:
        return next(self.tasks, None)

    async def finish(self, lease: Lease, outcome: Outcome) -> None:
        self.results[lease.job_id] = outcome
        if len(self.results) == COUNT:
            self.done.set()


async def run(work: list[Work], limit: int, delay: float) -> tuple[float, int]:
    async def load(lease: Lease) -> Work:
        return work[int(lease.job_id)]

    batch = Batch()
    adapter = Offload(load, limit, delay)
    pool = WorkerPool(batch, adapter, limit=limit, timeout=5)
    start = perf_counter()
    pool.start()
    try:
        await asyncio.wait_for(batch.done.wait(), timeout=30)
    finally:
        await pool.close()
        await adapter.close()
    wall = perf_counter() - start
    errors = sum(x.status != Status.SUCCEEDED for x in batch.results.values())
    return wall, errors


async def main() -> None:
    data = ROOT / "data"
    assignment = build_app(data / "assignments.json").assignments["even"]
    with (data / "submissions.jsonl").open("rb") as stream:
        first, second = parse_submission(next(stream)), parse_submission(next(stream))
    reference = tuple(
        replace(second, submission_id=f"ref-{i}", student_id=f"student-{i}") for i in range(20)
    )
    work = [
        Work(replace(first, submission_id=f"job-{i}"), assignment, "similarity", reference)
        for i in range(COUNT)
    ]
    rows = []
    for delay in (0.0, 0.02):
        for limit in (1, 3):
            trials = [await run(work, limit, delay) for _ in range(REPEATS)]
            wall = statistics.median(x[0] for x in trials)
            rows.append(
                {
                    "limit": limit,
                    "delay_s": delay,
                    "median_wall_s": wall,
                    "jobs_per_second": COUNT / wall,
                    "errors_total": sum(x[1] for x in trials),
                    "wall_s": [trial[0] for trial in trials],
                }
            )
    results = {
        "python": platform.python_version(),
        "system": platform.system(),
        "arch": platform.machine(),
        "jobs": COUNT,
        "references": len(reference),
        "repeats": REPEATS,
        "results": rows,
    }
    text = json.dumps(results, indent=2)
    print(text)
    (ROOT / "reports" / "jobs.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

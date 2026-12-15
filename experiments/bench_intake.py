"""Медиана приёма пачки в памяти. Подготовка данных не входит во время."""

import json
from pathlib import Path
from statistics import median
from time import perf_counter

from python_labs.application import build_app
from python_labs.sources import MemorySource

DATA = Path(__file__).resolve().parents[1] / "data"


def main() -> None:
    record = json.loads((DATA / "submissions.jsonl").read_bytes().splitlines()[0])
    rows = (json.dumps({**record, "submission_id": f"load-{i}"}) for i in range(1000))
    source = MemorySource("\n".join(rows).encode())
    times = []
    for _ in range(7):
        app = build_app(DATA / "assignments.json")
        start = perf_counter()
        summary = app.receive(source)
        times.append(1000 * (perf_counter() - start))
        if summary.accepted != 1000 or summary.errors:
            raise RuntimeError(summary)
    print(f"1000 записей, 7 запусков: медиана {median(times):.2f} мс")


if __name__ == "__main__":
    main()

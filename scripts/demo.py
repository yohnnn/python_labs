"""Живой HTTP-сценарий: не требует доступа к таблицам и не печатает токены."""

import argparse
import json
import os
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
REPORTS = "/submissions/s2/reports"


def auth(name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {os.environ[name]}"}


def run(client: httpx.Client, *, cancel: bool) -> dict[str, Any]:
    row = (ROOT / "data" / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[1]
    result = client.post("/submissions", json=json.loads(row))
    result.raise_for_status()
    request = {"analyzer_id": "template", "idempotency_key": uuid4().hex}
    job = client.post("/submissions/s2/analysis", json=request)
    job.raise_for_status()
    job_id = job.json()["job_id"]
    print("job:", job_id)
    deadline = monotonic() + 30
    while monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}")
        status.raise_for_status()
        state = status.json()["status"]
        if state == "running" and cancel:
            print("running → отмена")
            response = client.post(f"/jobs/{job_id}/cancel")
            response.raise_for_status()
            cancelled: dict[str, Any] = response.json()
            return cancelled
        if state not in ("queued", "running"):
            if cancel:
                raise RuntimeError("Увеличьте DEMO_DELAY у сервера и повторите отмену")
            if state != "succeeded":
                raise RuntimeError(f"Статус: {state}, причина: {status.json()['error_code']}")
            reports = client.get(REPORTS)
            reports.raise_for_status()
            return next(report for report in reports.json() if report["job_id"] == job_id)
        sleep(0.05)
    raise TimeoutError("Задание не завершилось за 30 с")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("analyze", "cancel", "reports"))
    args = parser.parse_args()
    with httpx.Client(
        base_url="http://127.0.0.1:8000", headers=auth("OTHER_STUDENT_TOKEN"), trust_env=False
    ) as client:
        if args.action == "reports":
            response = client.get(REPORTS)
            response.raise_for_status()
            result = response.json()
        else:
            result = run(client, cancel=args.action == "cancel")
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

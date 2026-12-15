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


def run(client: httpx.Client, action: str) -> dict[str, Any]:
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
        if state == "running" and action == "start":
            running: dict[str, Any] = status.json()
            return running
        if state == "running" and action == "cancel":
            print("running → отмена")
            response = client.post(f"/jobs/{job_id}/cancel")
            response.raise_for_status()
            cancelled: dict[str, Any] = response.json()
            return cancelled
        if state not in ("queued", "running"):
            if action != "analyze":
                raise RuntimeError("Увеличьте DEMO_DELAY у сервера и повторите запуск")
            if state != "succeeded":
                raise RuntimeError(f"Статус: {state}, причина: {status.json()['error_code']}")
            reports = client.get(REPORTS)
            reports.raise_for_status()
            return next(report for report in reports.json() if report["job_id"] == job_id)
        sleep(0.05)
    raise TimeoutError("Задание не завершилось за 30 с")


def review(client: httpx.Client) -> dict[str, Any]:
    source = client.get("/submissions/s2")
    source.raise_for_status()
    reports = client.get(REPORTS)
    reports.raise_for_status()
    if not reports.json():
        raise SystemExit("Сначала запустите analyze.")
    report = reports.json()[-1]
    print(json.dumps({"submission": source.json(), "report": report}, indent=2, ensure_ascii=False))
    outcome = input("Решение (no_issue / needs_clarification / policy_violation): ").strip()
    reason = input("Обоснование для студента: ").strip()
    response = client.post(
        f"/reports/{report['report_id']}/decisions", json={"outcome": outcome, "rationale": reason}
    )
    if response.status_code == 422:
        raise SystemExit(response.json()["message"])
    response.raise_for_status()
    saved: dict[str, Any] = response.json()
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("analyze", "start", "cancel", "reports", "review", "diagnostics", "attempts"),
    )
    parser.add_argument("--job-id", help="идентификатор для attempts")
    args = parser.parse_args()
    role = "TEACHER_TOKEN" if args.action in ("review", "diagnostics") else "OTHER_STUDENT_TOKEN"
    with httpx.Client(
        base_url="http://127.0.0.1:8000", headers=auth(role), trust_env=False
    ) as client:
        if args.action in ("reports", "diagnostics", "attempts"):
            if args.action == "attempts" and not args.job_id:
                parser.error("укажите --job-id")
            routes = {
                "reports": REPORTS,
                "diagnostics": "/diagnostics",
                "attempts": f"/jobs/{args.job_id}/attempts",
            }
            response = client.get(routes[args.action])
            response.raise_for_status()
            result = response.json()
        elif args.action == "review":
            result = review(client)
        else:
            result = run(client, args.action)
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .adapters import import_lines
from .application import build_app
from .domain import LabError
from .ingest import IntakeService, MemoryRepository
from .sources import JsonlSource


def _analyze(path: Path, config: Path, analyzer: str | None) -> int:
    app = build_app(config)
    if analyzer is not None and analyzer not in app.analysis.names:
        raise LabError("config", "analyzer", f"анализатор не подключён: {analyzer}")
    names = (analyzer,) if analyzer is not None else app.analysis.names
    summary = app.receive(JsonlSource(path))
    reports = []
    errors = []
    for submission in app.repository:
        for name in names:
            try:
                reports.append(asdict(app.analyze(name, submission)))
            except LabError as exc:
                errors.append({"submission_id": submission.submission_id, **exc.details()})
    result = {**asdict(summary), "reports": reports, "analysis_errors": errors}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(bool(summary.errors or errors))


def main() -> int:
    parser = argparse.ArgumentParser(prog="python-labs")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="проверить и принять сдачи из JSONL")
    importer.add_argument("file", type=Path)
    analyze = commands.add_parser("analyze", help="принять сдачи и запустить анализаторы")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--config", type=Path, default=Path("data/assignments.json"))
    analyze.add_argument("--analyzer", help="имя подключённого анализатора (по умолчанию все)")
    args = parser.parse_args()
    try:
        if args.command == "analyze":
            return _analyze(args.file, args.config, args.analyzer)
        with JsonlSource(args.file).open() as lines:
            summary = import_lines(lines, IntakeService(MemoryRepository()))
    except LabError as exc:
        parser.error(json.dumps(exc.details(), ensure_ascii=False))
    except OSError as exc:
        parser.error(str(exc))
    print(json.dumps(asdict(summary), ensure_ascii=False))
    return int(bool(summary.errors))

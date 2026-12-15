import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .adapters import import_lines
from .application import build_app
from .domain import LabError
from .ingest import IntakeService, MemoryRepository
from .similarity.catalog import IndexedCatalog, ScanCatalog, load_corpus
from .similarity.service import ComparisonService, compare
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


def _compare(args: argparse.Namespace) -> int:
    app = build_app(args.config)
    catalog = IndexedCatalog() if args.strategy == "index" else ScanCatalog()
    summary = load_corpus(JsonlSource(args.file), app.assignments, catalog, method=args.method)
    query = catalog.get(args.submission_id)
    if args.assignment_id and args.assignment_id != query.assignment_id:
        raise LabError("not_found", "assignment_id", "в задании нет такой сдачи")
    if args.other is not None:
        result = asdict(compare(query, catalog.get(args.other), threshold=args.threshold))
    else:
        result = asdict(
            ComparisonService(catalog).top_k(
                args.submission_id,
                args.top_k,
                assignment_id=args.assignment_id,
                threshold=args.threshold,
            )
        )
    print(json.dumps({**asdict(summary), "result": result}, indent=2, ensure_ascii=False))
    return int(bool(summary.errors))


def main() -> int:
    parser = argparse.ArgumentParser(prog="python-labs")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="проверить и принять сдачи из JSONL")
    importer.add_argument("file", type=Path)
    analyze = commands.add_parser("analyze", help="принять сдачи и запустить анализаторы")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--config", type=Path, default=Path("data/assignments.json"))
    analyze.add_argument("--analyzer", help="имя подключённого анализатора (по умолчанию все)")
    search = commands.add_parser("compare", help="сравнить пару или найти похожие сдачи")
    search.add_argument("file", type=Path)
    search.add_argument("submission_id")
    search.add_argument("--config", type=Path, default=Path("data/corpus/assignments.json"))
    search.add_argument("--assignment-id")
    search.add_argument("--method", choices=("token", "normalized"), default="token")
    search.add_argument("--strategy", choices=("scan", "index"), default="scan")
    search.add_argument("--threshold", type=float, help="порог сигнала для ручного разбора")
    selection = search.add_mutually_exclusive_group()
    selection.add_argument("--with", dest="other", help="ID второй сдачи")
    selection.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    try:
        if args.command == "compare":
            return _compare(args)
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

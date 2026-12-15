"""Тестовый адаптер вместо HTTP; строки с ошибками не прерывают пакет."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from .domain import LabError
from .ingest import IntakeService
from .schemas import parse_submission


@dataclass(slots=True)
class ImportSummary:
    accepted: int = 0
    duplicate: int = 0
    errors: list[dict[str, str | int]] = field(default_factory=list)


def import_lines(lines: Iterable[str | bytes], service: IntakeService) -> ImportSummary:
    summary = ImportSummary()
    for number, line in enumerate(lines, 1):
        try:
            status, _ = service.accept(parse_submission(line))
        except LabError as exc:
            summary.errors.append({"line": number, **exc.details()})
        else:
            if status == "accepted":
                summary.accepted += 1
            else:
                summary.duplicate += 1
    return summary

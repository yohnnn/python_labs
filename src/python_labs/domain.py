"""Доменные данные: нет зависимостей от Pydantic, транспорта и хранения."""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal


def digest(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class LabError(Exception):
    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code, self.field, self.message = code, field, message

    def details(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field, "message": self.message}


@dataclass(frozen=True, slots=True)
class AIDeclaration:
    used: bool
    description: str = ""


@dataclass(frozen=True, slots=True)
class Submission:
    submission_id: str
    student_id: str
    assignment_id: str
    timestamp: datetime
    text: str
    code: str
    ai_declaration: AIDeclaration

    @property
    def submission_hash(self) -> str:
        data = asdict(self)
        data["timestamp"] = self.timestamp.astimezone(UTC).isoformat()
        return digest(data)


@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    title: str
    template: str

    @property
    def template_lines(self) -> frozenset[str]:
        return frozenset(line for line in self.template.splitlines() if line.strip())


@dataclass(frozen=True, slots=True)
class Evidence:
    source: Literal["text", "code"]
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    submission_id: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    kind: Literal["rubric_feedback", "similarity"]
    score: float | None
    explanation: str
    evidence: tuple[Evidence, ...] = ()
    review_required: bool = False

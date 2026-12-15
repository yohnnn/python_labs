"""Синхронный контракт анализатора и независимая от его реализации диспетчеризация."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Protocol

from .domain import AnalysisReport, Assignment, LabError, Submission, digest


class SubmissionReader(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...


@dataclass(frozen=True, slots=True)
class Context:
    assignment: Assignment
    submissions: SubmissionReader

    @property
    def config_hash(self) -> str:
        return digest(asdict(self.assignment))


class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport: ...


class AnalysisService:
    def __init__(self, analyzers: Mapping[str, Analyzer]) -> None:
        self._analyzers = dict(analyzers)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._analyzers)

    def analyze(self, name: str, submission: Submission, context: Context) -> AnalysisReport:
        analyzer = self._analyzers.get(name)
        if analyzer is None:
            raise LabError("config", "analyzers", f"анализатор не подключён: {name}")
        if submission.assignment_id != context.assignment.assignment_id:
            raise LabError("schema", "assignment_id", "задание не соответствует сдаче")
        try:
            report = analyzer.analyze(submission, context)
            if (
                report.submission_id != submission.submission_id
                or report.analyzer_id != name
                or report.analyzer_version != analyzer.analyzer_version
                or report.config_hash != context.config_hash
                or (report.score is not None and not 0 <= report.score <= 1)
            ):
                raise ValueError("нарушен контракт отчёта")
            limits = {
                "code": len(submission.code.splitlines()),
                "text": len(submission.text.splitlines()),
            }
            for span in report.evidence:
                if span.source not in ("text", "code"):
                    raise ValueError("неизвестный источник")
                if not 1 <= span.start_line <= span.end_line <= limits[span.source]:
                    raise ValueError("несуществующий диапазон строк")
        except Exception as exc:
            raise LabError("analyzer", name, "не удалось получить корректный отчёт") from exc
        return report

"""Единственное место сборки приложения. Собираем репозиторий и реестр."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import StringConstraints

from .adapters import ImportSummary, import_lines
from .analysis import AnalysisService, Analyzer, Context
from .analyzers import DeclarationAnalyzer, LengthAnalyzer, TemplateAnalyzer
from .domain import AnalysisReport, Assignment, LabError, Submission
from .ingest import IntakeService, MemoryRepository
from .schemas import Identifier, StrictInput
from .sources import Source


class AssignmentInput(StrictInput):
    assignment_id: Identifier
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    template: str


class Settings(StrictInput):
    assignments: list[AssignmentInput] = []
    analyzers: list[Identifier] = []


@dataclass
class Application:
    assignments: dict[str, Assignment]
    repository: MemoryRepository
    intake: IntakeService
    analysis: AnalysisService

    def receive(self, source: Source) -> ImportSummary:
        with source.open() as stream:
            return import_lines(stream, self.intake)

    def analyze(self, name: str, submission: Submission) -> AnalysisReport:
        assignment = self.assignments.get(submission.assignment_id)
        if assignment is None:
            raise LabError("schema", "assignment_id", "задание отсутствует в конфигурации")
        return self.analysis.analyze(name, submission, Context(assignment, self.repository))


class UnavailableAnalyzer:
    analyzer_version = "unavailable"

    def __init__(self, name: str) -> None:
        self.analyzer_id = name

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        raise LabError("config", "analyzers", "анализатор не подключён")


def build_app(
    config: Path, *, plugins: Mapping[str, Callable[[], Analyzer]] | None = None
) -> Application:
    settings = Settings.model_validate_json(config.read_bytes())

    assignments = {
        row.assignment_id: Assignment(**row.model_dump()) for row in settings.assignments
    }
    factories: dict[str, Callable[[], Analyzer]] = {
        "length": LengthAnalyzer,
        "template": TemplateAnalyzer,
        "ai-declaration": DeclarationAnalyzer,
    }
    if plugins:
        if factories.keys() & plugins.keys():
            raise LabError("config", "analyzers", "нельзя подменить встроенный анализатор")
        factories.update(plugins)

    enabled: dict[str, Analyzer] = {}
    for name in settings.analyzers:
        if name in factories:
            enabled[name] = factories[name]()
        else:
            enabled[name] = UnavailableAnalyzer(name)

    repository = MemoryRepository()
    return Application(assignments, repository, IntakeService(repository), AnalysisService(enabled))

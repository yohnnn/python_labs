import heapq
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Protocol

from ..domain import Evidence, LabError
from .features import VERSION, Features, Gram


class CandidateSource(Protocol):
    version: str

    def get(self, submission_id: str) -> Features: ...

    def candidates(self, query: Features) -> Iterable[Features]: ...


@dataclass(frozen=True, slots=True)
class Match:
    left: Evidence
    right: Evidence


@dataclass(frozen=True, slots=True)
class PairReport:
    left_id: str
    right_id: str
    assignment_id: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    score: float | None
    review_required: bool
    threshold: float | None
    explanation: str
    shared_grams: int
    evidence: tuple[Match, ...]
    left_template: tuple[int, ...]
    right_template: tuple[int, ...]


def _jaccard(a: Features, b: Features) -> tuple[float | None, set[Gram]]:
    if a.error or b.error:
        return None, set()
    common = a.positions.keys() & b.positions.keys()
    union_size = len(a.positions) + len(b.positions) - len(common)
    return (len(common) / union_size if union_size else None), common


def compare(a: Features, b: Features, *, threshold: float | None = None) -> PairReport:
    if a.student_id == b.student_id or a.submission_id == b.submission_id:
        raise LabError("excluded", "student_id", "нельзя сравнивать сдачи одного студента")
    if a.assignment_id != b.assignment_id:
        raise LabError("excluded", "assignment_id", "разные задания")
    if a.config_hash != b.config_hash:
        raise LabError("stale_index", "config_hash", "несовместимые признаки")
    if threshold is not None and not 0 < threshold <= 1:
        raise LabError("config", "threshold", "ожидается порог в (0, 1]")
    score, common = _jaccard(a, b)
    if a.error or b.error:
        reason = "; ".join(f"{x.submission_id}: {x.error}" for x in (a, b) if x.error)
    elif score is None:
        reason = "Недостаточно данных: обе работы не содержат триграмм."
    else:
        reason = "Jaccard по токеновым триграммам. Сходство не доказывает нарушение."
    if a.method == "normalized":
        reason += " Имена заменены по порядку первого появления."
    if a.template_lines or b.template_lines:
        reason += " Точные строки разрешённого шаблона исключены."
    # Сохраняем первые три разные пары диапазонов в порядке строк исходной сдачи.
    spans = {Match(a.positions[g], b.positions[g]) for g in common}
    ordered = sorted(
        spans,
        key=lambda x: (x.left.start_line, x.left.end_line, x.right.start_line, x.right.end_line),
    )
    return PairReport(
        a.submission_id,
        b.submission_id,
        a.assignment_id,
        a.method,
        VERSION,
        a.config_hash,
        score,
        score is not None and threshold is not None and score >= threshold,
        threshold,
        reason,
        len(common),
        tuple(ordered[:3]),
        a.template_lines,
        b.template_lines,
    )


@dataclass(frozen=True, slots=True)
class SearchResult:
    submission_id: str
    assignment_id: str
    index_version: str
    comparisons: int
    undefined: int
    matches: tuple[PairReport, ...]
    processing_error: str | None


class ComparisonService:
    def __init__(self, source: CandidateSource) -> None:
        self._source = source

    def top_k(
        self,
        submission_id: str,
        k: int,
        *,
        assignment_id: str | None = None,
        threshold: float | None = None,
    ) -> SearchResult:
        if k < 1:
            raise LabError("config", "k", "ожидается положительное число кандидатов")
        if threshold is not None and not 0 < threshold <= 1:
            raise LabError("config", "threshold", "ожидается порог в (0, 1]")
        query = self._source.get(submission_id)
        if assignment_id is not None and query.assignment_id != assignment_id:
            raise LabError("not_found", "assignment_id", "в задании нет такой сдачи")

        comparisons = undefined = 0

        def ranked() -> Iterator[tuple[float, str]]:
            nonlocal comparisons, undefined
            for other in self._source.candidates(query):
                if (
                    query.submission_id == other.submission_id
                    or query.student_id == other.student_id
                    or query.assignment_id != other.assignment_id
                ):
                    continue
                if query.config_hash != other.config_hash:
                    raise LabError("stale_index", "config_hash", "несовместимые признаки")
                comparisons += 1
                score, _ = _jaccard(query, other)
                if score is None:
                    undefined += 1
                else:
                    yield -score, other.submission_id

        best = heapq.nsmallest(k, ranked())
        matches = tuple(
            compare(query, self._source.get(other_id), threshold=threshold) for _, other_id in best
        )
        return SearchResult(
            query.submission_id,
            query.assignment_id,
            self._source.version,
            comparisons,
            undefined,
            matches,
            query.error,
        )

"""Адаптер лучшего совпадения к общему контракту ЛР 1."""

from ..analysis import Context
from ..domain import AnalysisReport, LabError, Submission
from .features import VERSION, feature_config
from .service import CandidateSource, ComparisonService


class SimilarityAnalyzer:
    analyzer_id = "similarity"
    analyzer_version = VERSION

    def __init__(self, source: CandidateSource, threshold: float) -> None:
        self._source = source
        self._threshold = threshold

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        query = self._source.get(submission.submission_id)
        if (
            submission.submission_hash != query.submission_hash
            or feature_config(context.assignment, query.method) != query.config_hash
        ):
            raise LabError("stale_index", "config_hash", "сдача или настройки изменились")
        result = ComparisonService(self._source).top_k(
            submission.submission_id,
            1,
            assignment_id=context.assignment.assignment_id,
            threshold=self._threshold,
        )
        best = result.matches[0] if result.matches else None
        reason = result.processing_error or "Нет сопоставимых кандидатов."
        if best:
            reason = f"Кандидат {best.right_id}, порог {self._threshold:g}. {best.explanation}"
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            context.config_hash,
            kind="similarity",
            score=best.score if best else None,
            explanation=reason,
            evidence=tuple(x.left for x in best.evidence) if best else (),
            review_required=best.review_required if best else False,
        )

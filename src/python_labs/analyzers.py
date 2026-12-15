from .analysis import Context
from .domain import AnalysisReport, Evidence, Submission


class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        text_count = sum(bool(line.strip()) for line in submission.text.splitlines())
        code_count = sum(bool(line.strip()) for line in submission.code.splitlines())
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            context.config_hash,
            kind="rubric_feedback",
            score=None,
            explanation=f"Непустых строк текста: {text_count}; кода: {code_count}.",
        )


class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        template = context.assignment.template_lines
        lines = submission.code.splitlines()
        total = sum(bool(line.strip()) for line in lines)
        evidence = tuple(
            Evidence("code", i, i) for i, line in enumerate(lines, 1) if line in template
        )
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            context.config_hash,
            kind="similarity",
            score=len(evidence) / total if total else None,
            explanation=f"Со строками шаблона совпало {len(evidence)} из {total} непустых "
            "строк кода. Это разрешённое совпадение, а не признак нарушения.",
            evidence=evidence,
        )


class DeclarationAnalyzer:
    """Пример расширения на защите: проверяет и данные, пришедшие в обход DTO."""

    analyzer_id = "ai-declaration"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: Context) -> AnalysisReport:
        declaration = submission.ai_declaration
        missing = declaration.used and not declaration.description.strip()
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            context.config_hash,
            kind="rubric_feedback",
            score=None,
            explanation="Нужно описание использования ИИ." if missing else "Декларация заполнена.",
            review_required=missing,
        )

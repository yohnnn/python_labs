"""Решение принимает преподаватель, не автоматический анализатор."""

from typing import Any, Literal, Self

from pydantic import Field, model_validator

from ..schemas import StrictInput
from .config import Principal
from .models import TeacherDecision


class DecisionInput(StrictInput):
    outcome: Literal["no_issue", "needs_clarification", "policy_violation"]
    rationale: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.outcome == "policy_violation" and not self.rationale.strip():
            raise ValueError("нарушение требует обоснования преподавателя")
        if "\x00" in self.rationale:
            raise ValueError("недопустимый символ в обосновании")
        return self


def feedback(row: TeacherDecision, actor: Principal) -> dict[str, Any]:
    result: dict[str, Any] = {
        "decision_id": row.decision_id,
        "report_id": row.report_id,
        "outcome": row.outcome,
        "rationale": row.rationale,
        "created_at": row.created_at,
    }
    if actor.role == "teacher":
        result["teacher_id"] = row.teacher_id
    return result

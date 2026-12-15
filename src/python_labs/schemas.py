"""Входные DTO и единственная граница разбора недоверенного JSON."""

import json
from datetime import UTC, datetime
from typing import Annotated, NoReturn, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from .domain import AIDeclaration, LabError, Submission

Identifier = Annotated[str, StringConstraints(pattern=r"^\S+$")]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class DeclarationInput(StrictInput):
    used: bool
    description: str = ""

    @model_validator(mode="after")
    def check_description(self) -> Self:
        if self.used and not self.description.strip():
            raise ValueError("при used=true необходимо описать использование ИИ")
        return self


class SubmissionInput(StrictInput):
    submission_id: Identifier
    student_id: Identifier
    assignment_id: Identifier
    timestamp: datetime
    text: str
    code: str
    ai_declaration: DeclarationInput

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, value: object) -> datetime:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("ожидается дата и время ISO 8601 с T и часовым поясом")
        try:
            result = datetime.fromisoformat(value)
            if result.utcoffset() is None:
                raise ValueError("нет часового пояса")
            # Исключаем даты, не представимые в UTC, до вычисления хеша.
            result.astimezone(UTC)
        except (ValueError, OverflowError) as exc:
            raise ValueError("некорректная дата или отсутствует часовой пояс") from exc
        return result

    def to_domain(self) -> Submission:
        return Submission(
            submission_id=self.submission_id,
            student_id=self.student_id,
            assignment_id=self.assignment_id,
            timestamp=self.timestamp,
            text=self.text,
            code=self.code,
            ai_declaration=AIDeclaration(**self.ai_declaration.model_dump()),
        )


def _invalid_constant(value: str) -> NoReturn:
    raise ValueError(f"{value} не входит в стандарт JSON")


def parse_submission(raw: str | bytes) -> Submission:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        payload = json.loads(raw, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise LabError("format", "$", "ожидается корректный JSON в UTF-8") from exc
    try:
        return SubmissionInput.model_validate(payload).to_domain()
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"])) or "$"
        message = {
            "missing": "обязательное поле отсутствует",
            "extra_forbidden": "неизвестное поле",
            "string_type": "ожидается строка",
            "bool_type": "ожидается true или false",
            "string_pattern_mismatch": "нужен непустой идентификатор без пробелов",
            "model_type": "ожидается объект",
        }.get(error["type"], error["msg"].removeprefix("Value error, "))
        raise LabError("schema", field, message) from exc

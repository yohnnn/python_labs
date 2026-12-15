import ast
import io
import keyword
import tokenize
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from ..domain import Assignment, Evidence, LabError, Submission, digest

Method = Literal["token", "normalized"]
Gram = tuple[str, str, str]
VERSION = "1.0"
SKIP = frozenset(
    {
        tokenize.ENCODING,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.ENDMARKER,
        tokenize.COMMENT,
    }
)


@dataclass(frozen=True, slots=True)
class Features:
    submission_id: str
    student_id: str
    assignment_id: str
    submission_hash: str
    config_hash: str
    method: Method
    positions: Mapping[Gram, Evidence]
    template_lines: tuple[int, ...]
    error: str | None


def _positions(code: str, excluded: set[int], method: Method) -> dict[Gram, Evidence]:
    """Храним первое вхождение каждой триграммы, а не все попарные совпадения."""
    ast.parse(code)
    aliases: dict[str, str] = {}
    tokens: list[tuple[str, int, int]] = []
    for token in tokenize.generate_tokens(io.StringIO(code, newline=None).readline):
        if token.type in SKIP:
            continue
        start, end = token.start[0], token.end[0]
        if any(line in excluded for line in range(start, end + 1)):
            continue
        value = token.string
        if method == "normalized" and token.type == tokenize.NAME and not keyword.iskeyword(value):
            value = aliases.setdefault(value, f"@{len(aliases)}")
        tokens.append((value, start, end))

    result: dict[Gram, Evidence] = {}
    for i in range(len(tokens) - 2):
        a, b, c = tokens[i : i + 3]
        gram = (a[0], b[0], c[0])
        if gram not in result:
            result[gram] = Evidence("code", a[1], c[2])
    return result


def feature_config(assignment: Assignment, method: Method) -> str:
    if method not in ("token", "normalized"):
        raise LabError("config", "method", "неизвестный метод")
    return digest({"method": method, "version": VERSION, "template": assignment.template})


class FeatureCache:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], Features] = {}

    def extract(
        self, submission: Submission, assignment: Assignment, method: Method = "token"
    ) -> Features:
        if submission.assignment_id != assignment.assignment_id:
            raise LabError("schema", "assignment_id", "задание не соответствует сдаче")
        config_hash = feature_config(assignment, method)
        key = submission.submission_hash, config_hash
        if key in self._data:
            return self._data[key]

        allowed = assignment.template_lines
        excluded = {
            i for i, line in enumerate(submission.code.splitlines(), start=1) if line in allowed
        }
        error = None
        try:
            positions = _positions(submission.code, excluded, method)
        except (SyntaxError, ValueError, tokenize.TokenError, RecursionError) as exc:
            line_no = getattr(exc, "lineno", None)
            error = type(exc).__name__ + (f": строка {line_no}" if line_no else "")
            positions = {}
        value = Features(
            submission.submission_id,
            submission.student_id,
            submission.assignment_id,
            *key,
            method,
            MappingProxyType(positions),
            tuple(sorted(excluded)),
            error,
        )
        self._data[key] = value
        return value

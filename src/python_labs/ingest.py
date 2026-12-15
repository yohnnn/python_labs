from collections.abc import Iterator
from typing import Literal, Protocol

from .domain import LabError, Submission


class SubmissionRepository(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...

    def add(self, submission: Submission) -> None: ...


class MemoryRepository:
    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}

    def get(self, submission_id: str) -> Submission | None:
        return self._items.get(submission_id)

    def add(self, submission: Submission) -> None:
        if submission.submission_id in self._items:
            raise LabError("conflict", "submission_id", "идентификатор уже существует")
        self._items[submission.submission_id] = submission

    def __iter__(self) -> Iterator[Submission]:
        return iter(self._items.values())

    def __len__(self) -> int:
        return len(self._items)


class IntakeService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self._repository = repository

    def accept(self, submission: Submission) -> tuple[Literal["accepted", "duplicate"], Submission]:
        stored = self._repository.get(submission.submission_id)
        if stored is None:
            self._repository.add(submission)
            return "accepted", submission
        if stored.submission_hash == submission.submission_hash:
            return "duplicate", stored
        raise LabError("conflict", "submission_id", "сдача уже принята с другим содержимым")

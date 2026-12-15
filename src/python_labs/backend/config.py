"""Локальная учебная аутентификация, не регистрация пользователей."""

import os
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from typing import Literal

from .retry import RetryPolicy


@dataclass(frozen=True, slots=True)
class Principal:
    role: Literal["student", "teacher"]
    subject: str
    assignments: tuple[str, ...] = ()

    @property
    def scope(self) -> str:
        return f"{self.role}:{self.subject}"

    def may_read(self, student_id: str, assignment_id: str) -> bool:
        if self.role == "student":
            return self.subject == student_id
        return assignment_id in self.assignments


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    tokens: dict[str, Principal] = field(repr=False)
    assignments: Path = Path("data/assignments.json")
    concurrency_limit: int = 3
    queue_limit: int = 32
    timeout: float = 10
    demo_delay: float = 0
    retry: RetryPolicy = field(default_factory=RetryPolicy)

    def __post_init__(self) -> None:
        if not self.database_url.startswith("postgresql+asyncpg://"):
            raise ValueError("проверьте DATABASE_URL для PostgreSQL + asyncpg")
        if not self.tokens or any(not key.strip() for key in self.tokens):
            raise ValueError("нужны непустые токены")
        if min(self.concurrency_limit, self.queue_limit) < 1:
            raise ValueError("лимиты должны быть положительными")
        if not (
            isfinite(self.timeout)
            and isfinite(self.demo_delay)
            and self.timeout > 0
            and self.demo_delay >= 0
        ):
            raise ValueError("проверьте тайм-аут и задержку")

    @classmethod
    def from_env(cls) -> "Settings":
        roles = {
            "STUDENT_TOKEN": Principal("student", "u1"),
            "OTHER_STUDENT_TOKEN": Principal("student", "u2"),
            "TEACHER_TOKEN": Principal("teacher", "t1", ("even",)),
            "OTHER_TEACHER_TOKEN": Principal("teacher", "t2", ("total",)),
        }
        tokens = {os.environ[name]: principal for name, principal in roles.items()}
        if len(tokens) != len(roles):
            raise ValueError("токены разных пользователей не должны совпадать")
        return cls(
            database_url=os.environ["DATABASE_URL"],
            tokens=tokens,
            assignments=Path(os.getenv("ASSIGNMENTS_FILE", "data/assignments.json")),
            concurrency_limit=int(os.getenv("CONCURRENCY_LIMIT", "3")),
            queue_limit=int(os.getenv("QUEUE_LIMIT", "32")),
            timeout=float(os.getenv("JOB_TIMEOUT", "10")),
            demo_delay=float(os.getenv("DEMO_DELAY", "0")),
            retry=RetryPolicy(
                max_attempts=int(os.getenv("MAX_ATTEMPTS", "3")),
                base_seconds=float(os.getenv("BACKOFF_SECONDS", "0.25")),
                jitter=float(os.getenv("JITTER", "0.2")),
            ),
        )

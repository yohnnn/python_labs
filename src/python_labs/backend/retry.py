"""Повтор разрешён только для заведомо временных ошибок."""

import random
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite


class TransientError(Exception):
    """Адаптер явно сообщил о временной недоступности."""


class InvalidCode(Exception):
    """Постоянная ошибка входа, повтор того же текста не поможет."""


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 0.25
    jitter: float = 0.2
    sample: Callable[[], float] = random.random

    def __post_init__(self) -> None:
        if not 1 <= self.max_attempts <= 20:
            raise ValueError("MAX_ATTEMPTS должен быть от 1 до 20")
        if not isfinite(self.base_seconds) or self.base_seconds < 0:
            raise ValueError("BACKOFF_SECONDS должен быть неотрицательным")
        if not 0 <= self.jitter <= 1:
            raise ValueError("JITTER должен быть от 0 до 1")

    def delay(self, retries: int, code: str | None) -> float | None:
        if code not in ("transient", "interrupted") or retries + 1 >= self.max_attempts:
            return None
        delay: float = self.base_seconds * 2**retries
        return min(60.0, delay * (1 + self.jitter * self.sample()))

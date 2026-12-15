"""Оба адаптера отдают строки как байты, чтобы локализовать ошибки UTF-8."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Protocol


class Source(Protocol):
    def open(self) -> BinaryIO: ...


@dataclass(frozen=True, slots=True)
class JsonlSource:
    path: Path

    def open(self) -> BinaryIO:
        return self.path.open("rb")


@dataclass(frozen=True, slots=True)
class MemorySource:
    data: bytes

    def open(self) -> BinaryIO:
        return BytesIO(self.data)

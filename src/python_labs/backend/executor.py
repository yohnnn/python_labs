"""Ограниченный пул. Очередь выдаёт задания, адаптер вычисляет результат."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from ..domain import AnalysisReport
from .retry import InvalidCode, TransientError


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class Lease:
    job_id: str
    attempt_no: int


@dataclass(frozen=True, slots=True)
class Outcome:
    status: Status
    report: AnalysisReport | None = None
    error_code: str | None = None


class Queue(Protocol):
    async def claim(self) -> Lease | None: ...
    async def finish(self, lease: Lease, outcome: Outcome) -> None: ...


Adapter = Callable[[Lease], Awaitable[AnalysisReport]]


class WorkerPool:
    """Ровно limit потребителей. Одна ошибка не отменяет остальные задания."""

    def __init__(
        self, queue: Queue, analyze: Adapter, *, limit: int, timeout: float, poll: float = 0.5
    ) -> None:
        if limit < 1 or timeout <= 0 or poll <= 0:
            raise ValueError("лимиты должны быть положительными")
        self.queue = queue
        self.analyze = analyze
        self.limit, self.timeout, self.poll = limit, timeout, poll
        self._wake = asyncio.Event()
        self._workers: list[asyncio.Task[None]] = []
        self._active: dict[str, asyncio.Task[Outcome]] = {}
        self._stopping = False

    def start(self) -> None:
        if self._workers:
            raise RuntimeError("пул уже запущен")
        self._stopping = False
        self._workers = [asyncio.create_task(self._worker()) for _ in range(self.limit)]

    def notify(self) -> None:
        # Событие ускоряет подбор; потеря сигнала не теряет запись в очереди.
        self._wake.set()

    def cancel(self, job_id: str) -> None:
        if task := self._active.get(job_id):
            task.cancel()

    def stop(self) -> None:
        self._stopping = True
        self.notify()
        for task in self._active.values():
            task.cancel()

    async def wait(self) -> None:
        await asyncio.gather(*self._workers)

    async def close(self) -> None:
        self.stop()
        results = await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _evaluate(self, lease: Lease) -> Outcome:
        try:
            async with asyncio.timeout(self.timeout):
                return Outcome(Status.SUCCEEDED, await self.analyze(lease))
        except TimeoutError:
            return Outcome(Status.TIMED_OUT, error_code="timeout")
        except TransientError:
            return Outcome(Status.FAILED, error_code="transient")
        except InvalidCode:
            return Outcome(Status.FAILED, error_code="invalid_code")
        except Exception:
            return Outcome(Status.FAILED, error_code="adapter_error")

    async def _perform(self, lease: Lease) -> Outcome:
        if self._stopping:
            return Outcome(Status.FAILED, error_code="interrupted")
        task = asyncio.create_task(self._evaluate(lease))
        self._active[lease.job_id] = task
        try:
            return await task
        except asyncio.CancelledError:
            # Отмена задания и отмена самого потребителя — разные события.
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            if self._stopping:
                return Outcome(Status.FAILED, error_code="interrupted")
            return Outcome(Status.CANCELLED, error_code="cancelled")
        finally:
            del self._active[lease.job_id]

    async def _worker(self) -> None:
        while not self._stopping:
            self._wake.clear()
            lease = await self.queue.claim()
            if lease is not None:
                result = await self._perform(lease)
                await self.queue.finish(lease, result)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.poll)

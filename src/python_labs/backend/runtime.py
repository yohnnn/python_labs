"""Одна группа потребителей. После потери БД сначала останавливаем всю группу."""

import asyncio
from contextlib import suppress

from .database import STORAGE_ERRORS
from .diagnostics import JobEvent
from .executor import WorkerPool
from .queue import JobQueue


class Runtime:
    def __init__(self, queue: JobQueue, pool: WorkerPool) -> None:
        self.queue, self.pool = queue, pool
        self.ready = False
        self._stop = asyncio.Event()
        self._started = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._supervise())
        await self._started.wait()
        if self._task.done():
            await self._task

    async def close(self) -> None:
        self._stop.set()
        self.pool.stop()
        if self._task is not None:
            await self._task

    async def _supervise(self) -> None:
        outage = False
        while not self._stop.is_set():
            try:
                await self.queue.recover()
                if self._stop.is_set():
                    return
                outage = False
                self.pool.start()
                self.ready = True
                self._started.set()
                try:
                    await self.pool.wait()
                finally:
                    self.ready = False
                    await self.pool.close()
            except STORAGE_ERRORS:
                if not outage:
                    JobEvent("-", "-", 0, "unavailable", 0, "database_unavailable", "-").emit()
                    outage = True
            finally:
                # Даже если БД недоступна на старте, HTTP обслуживает liveness.
                self._started.set()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=1)

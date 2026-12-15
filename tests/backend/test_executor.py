import asyncio
import threading
import unittest
from pathlib import Path

from python_labs.application import build_app
from python_labs.backend.analysis import Offload, Work, analyze_sync
from python_labs.backend.executor import Lease, Outcome, Status, WorkerPool
from python_labs.domain import AnalysisReport
from python_labs.schemas import parse_submission

DATA = Path(__file__).resolve().parents[2] / "data"


class Batch:
    def __init__(self, total: int) -> None:
        self.left = iter(Lease(str(i), 1) for i in range(total))
        self.total = total
        self.results: dict[str, Outcome] = {}
        self.done = asyncio.Event()

    async def claim(self) -> Lease | None:
        return next(self.left, None)

    async def finish(self, lease: Lease, outcome: Outcome) -> None:
        self.results[lease.job_id] = outcome
        if len(self.results) == self.total:
            self.done.set()


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        with (DATA / "submissions.jsonl").open("rb") as stream:
            submission = parse_submission(next(stream))
        self.work = Work(
            submission, build_app(DATA / "assignments.json").assignments["even"], "length"
        )
        self.report = analyze_sync(self.work)

    async def test_twenty_jobs_limit_three_failure_is_local(self) -> None:
        batch = Batch(20)
        gate, full = asyncio.Event(), asyncio.Event()
        active = peak = 0

        async def analyze(lease: Lease) -> AnalysisReport:
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            if active == 3:
                full.set()
            try:
                await gate.wait()
                if lease.job_id == "5":
                    raise RuntimeError("controlled failure")
                return self.report
            finally:
                active -= 1

        pool = WorkerPool(batch, analyze, limit=3, timeout=5)
        pool.start()
        self.addAsyncCleanup(pool.close)
        await asyncio.wait_for(full.wait(), 2)
        self.assertEqual(active, 3)
        gate.set()
        await asyncio.wait_for(batch.done.wait(), 2)
        self.assertEqual((peak, active), (3, 0))
        self.assertEqual(batch.results["5"].error_code, "adapter_error")
        self.assertEqual(sum(r.status == Status.SUCCEEDED for r in batch.results.values()), 19)

    async def test_timeout_and_shutdown_cancel_hanging_adapter(self) -> None:
        for timeout in (True, False):
            with self.subTest(timeout=timeout):
                batch = Batch(1)
                started, cancelled = asyncio.Event(), asyncio.Event()

                async def hang(
                    lease: Lease,
                    started: asyncio.Event = started,
                    cancelled: asyncio.Event = cancelled,
                ) -> AnalysisReport:
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        cancelled.set()
                        raise
                    return self.report

                pool = WorkerPool(batch, hang, limit=1, timeout=0.05 if timeout else 5)
                pool.start()
                await asyncio.wait_for(started.wait(), 2)
                if timeout:
                    await asyncio.wait_for(batch.done.wait(), 2)
                await asyncio.wait_for(pool.close(), 2)
                self.assertTrue(cancelled.is_set())
                self.assertEqual(
                    batch.results["0"].error_code, "timeout" if timeout else "interrupted"
                )

    async def test_cancelling_await_does_not_release_cpu_slot(self) -> None:
        loop = asyncio.get_running_loop()
        started, loaded = asyncio.Event(), asyncio.Event()
        release = threading.Event()
        calls = 0

        async def load(lease: Lease) -> Work:
            if lease.job_id == "second":
                loaded.set()
            return self.work

        def compute(work: Work) -> AnalysisReport:
            nonlocal calls
            calls += 1
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError
            return self.report

        adapter = Offload(load, 1, compute=compute)
        try:
            first = asyncio.create_task(adapter(Lease("first", 1)))
            await asyncio.wait_for(started.wait(), 2)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            second = asyncio.create_task(adapter(Lease("second", 1)))
            await asyncio.wait_for(loaded.wait(), 2)
            self.assertEqual(calls, 1)
            release.set()
            self.assertEqual(await asyncio.wait_for(second, 2), self.report)
            self.assertEqual(calls, 2)
        finally:
            release.set()
            await adapter.close()

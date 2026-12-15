"""Снимок входа и адаптер синхронных анализаторов из ЛР 1–2."""

import ast
import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..analysis import AnalysisService, Analyzer, Context
from ..analyzers import DeclarationAnalyzer, LengthAnalyzer, TemplateAnalyzer
from ..domain import AnalysisReport, Assignment, Submission
from ..ingest import MemoryRepository
from ..similarity.analyzer import SimilarityAnalyzer
from ..similarity.catalog import ScanCatalog
from ..similarity.features import FeatureCache
from .executor import Lease
from .retry import InvalidCode

VERSIONS = {
    cls.analyzer_id: cls.analyzer_version
    for cls in (LengthAnalyzer, TemplateAnalyzer, DeclarationAnalyzer, SimilarityAnalyzer)
}


@dataclass(frozen=True, slots=True)
class Work:
    submission: Submission
    assignment: Assignment
    analyzer_id: str
    references: tuple[Submission, ...] = ()
    threshold: float = 0.16


def analyze_sync(work: Work) -> AnalysisReport:
    # Разбираем синтаксис в потоке, не выполняя ни одной инструкции сдачи.
    try:
        ast.parse(work.submission.code)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise InvalidCode from exc
    repository = MemoryRepository()
    repository.add(work.submission)
    analyzers: dict[str, Analyzer] = {
        "length": LengthAnalyzer(),
        "template": TemplateAnalyzer(),
        "ai-declaration": DeclarationAnalyzer(),
    }
    if work.analyzer_id == "similarity":
        catalog = ScanCatalog()
        cache = FeatureCache()
        for item in (work.submission, *work.references):
            catalog.add(cache.extract(item, work.assignment))
        analyzers["similarity"] = SimilarityAnalyzer(catalog, work.threshold)
    context = Context(work.assignment, repository)
    return AnalysisService(analyzers).analyze(work.analyzer_id, work.submission, context)


class Offload:
    """Потоки ограничены даже при тайм-ауте ожидания уже начатого вычисления."""

    def __init__(
        self,
        load: Callable[[Lease], Awaitable[Work]],
        limit: int,
        delay: float = 0,
        compute: Callable[[Work], AnalysisReport] = analyze_sync,
    ) -> None:
        self.load, self.delay, self.compute = load, delay, compute
        self._pool = ThreadPoolExecutor(max_workers=limit, thread_name_prefix="lab-analysis")
        self._slots = asyncio.Semaphore(limit)

    async def __call__(self, lease: Lease) -> AnalysisReport:
        work = await self.load(lease)
        if self.delay:
            await asyncio.sleep(self.delay)
        await self._slots.acquire()
        try:
            future = asyncio.get_running_loop().run_in_executor(self._pool, self.compute, work)
        except BaseException:
            self._slots.release()
            raise

        def done(result: asyncio.Future[AnalysisReport]) -> None:
            self._slots.release()
            if not result.cancelled():
                result.exception()  # поздний сбой после отмены ожидания

        future.add_done_callback(done)
        # Отмена await не освобождает физический слот до окончания потока.
        return await asyncio.shield(future)

    async def close(self) -> None:
        await asyncio.to_thread(self._pool.shutdown, wait=True, cancel_futures=True)

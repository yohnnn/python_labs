"""Хранилище признаков и потоковое наполнение из источников ЛР 1."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping

from ..adapters import ImportSummary
from ..domain import Assignment, LabError
from ..schemas import parse_submission
from ..sources import Source
from .features import FeatureCache, Features, Gram, Method


class ScanCatalog:
    version = "scan-v1"

    def __init__(self) -> None:
        self._records: dict[str, Features] = {}
        self._assignments: dict[str, dict[str, Features]] = {}

    def __len__(self) -> int:
        return len(self._records)

    def get(self, submission_id: str) -> Features:
        try:
            return self._records[submission_id]
        except KeyError as exc:
            raise LabError("not_found", "submission_id", "сдача не найдена") from exc

    def add(self, item: Features) -> bool:
        """True — добавили, False — идемпотентный повтор."""
        current = self._records.get(item.submission_id)
        if current and current.submission_hash != item.submission_hash:
            raise LabError("conflict", "submission_id", "содержимое сдачи изменилось")
        if current:
            return False
        self._records[item.submission_id] = item
        self._assignments.setdefault(item.assignment_id, {})[item.submission_id] = item
        return True

    def candidates(self, query: Features) -> Iterable[Features]:
        return self._assignments[query.assignment_id].values()


class IndexedCatalog(ScanCatalog):
    """Инвертированный индекс по разным токеновым триграммам внутри задания."""

    version = "token-postings-v2-short-exact"

    def __init__(self) -> None:
        super().__init__()
        self._built = False
        self._postings: dict[tuple[str, Gram], set[str]] = defaultdict(set)

    def add(self, item: Features) -> bool:
        if self._built:
            raise RuntimeError("для нового корпуса создайте новый индекс")
        return super().add(item)

    def build(self) -> None:
        if not self._built:
            for item in self._records.values():
                for gram in item.positions:
                    self._postings[item.assignment_id, gram].add(item.submission_id)
            self._built = True

    def candidates(self, query: Features) -> Iterable[Features]:
        self.build()
        # Одна общая триграмма часто отражает только синтаксис. Но если
        # это всё решение с обеих сторон, полное совпадение терять нельзя.
        counts: Counter[str] = Counter()
        for gram in query.positions:
            counts.update(self._postings[query.assignment_id, gram])
        for sid, common in counts.items():
            if common >= 2 or (len(query.positions) == 1 and len(self.get(sid).positions) == 1):
                yield self.get(sid)


def load_corpus(
    source: Source,
    assignments: Mapping[str, Assignment],
    catalog: ScanCatalog,
    *,
    cache: FeatureCache | None = None,
    method: Method = "token",
) -> ImportSummary:
    """Читаем и обрабатываем одну запись за раз; в каталоге не остаётся исходного кода."""
    extractor = cache if cache is not None else FeatureCache()
    result = ImportSummary()
    with source.open() as stream:
        for number, line in enumerate(stream, 1):
            try:
                submission = parse_submission(line)
                assignment = assignments.get(submission.assignment_id)
                if assignment is None:
                    raise LabError("schema", "assignment_id", "задание не найдено")
                added = catalog.add(extractor.extract(submission, assignment, method))
            except LabError as exc:
                result.errors.append({"line": number, **exc.details()})
            else:
                if added:
                    result.accepted += 1
                else:
                    result.duplicate += 1
    return result

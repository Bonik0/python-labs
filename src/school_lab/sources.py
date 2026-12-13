import copy
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Protocol

from school_lab.errors import SubmissionError
from school_lab.models import SourceRecord
from school_lab.parsing import decode_json


class SubmissionSource(Protocol):
    def open(self) -> AbstractContextManager[Iterator[SourceRecord]]: ...


class InMemorySource:
    def __init__(self, values: Sequence[object]) -> None:
        self._values = copy.deepcopy(tuple(values))

    def _records(self) -> Iterator[SourceRecord]:
        for number, raw in enumerate(self._values, start=1):
            yield SourceRecord(number, copy.deepcopy(raw))

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        yield self._records()


class JSONLSource:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _records(self, lines: Iterator[bytes]) -> Iterator[SourceRecord]:
        for line_no, line in enumerate(lines, start=1):
            try:
                raw = decode_json(line.decode("utf-8"))
            except UnicodeDecodeError:
                error = SubmissionError("invalid_json", "json", "Некорректный UTF-8")
                yield SourceRecord(line_no, error=error)
            except SubmissionError as error:
                yield SourceRecord(line_no, error=error)
            else:
                yield SourceRecord(line_no, raw=raw)

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        with self.path.open("rb") as handle:
            yield self._records(handle)

import json
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

import pytest

from school_lab.backend import import_source
from school_lab.errors import SubmissionError
from school_lab.models import ImportSummary, SourceRecord
from school_lab.parsing import decode_json
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import SubmissionService
from school_lab.sources import InMemorySource, JSONLSource, SubmissionSource


def write_jsonl(path, values):
    path.write_text(
        "".join(json.dumps(value) + "\n" for value in values), encoding="utf-8"
    )
    return JSONLSource(path)


@pytest.mark.parametrize("kind", ["jsonl", "memory"])
def test_source_contract(tmp_path, kind):
    values = [{"nested": ["первый"]}, {}, {"number": 2}]
    source: SubmissionSource
    if kind == "jsonl":
        source = write_jsonl(tmp_path / "source.jsonl", values)
    else:
        source = InMemorySource(values)
    expected = [
        SourceRecord(index, value) for index, value in enumerate(values, start=1)
    ]

    for _ in range(2):
        with source.open() as records:
            assert list(records) == expected


def test_in_memory_source_copies_input_and_output():
    values = [{"nested": ["original"]}]
    source = InMemorySource(values)

    with source.open() as records:
        next(records).raw["nested"].append("consumer")
    assert values == [{"nested": ["original"]}]
    values[0]["nested"].append("caller")

    with source.open() as records:
        assert next(records).raw == {"nested": ["original"]}


def test_import_with_interchangeable_sources(tmp_path, payload, service):
    values = [payload, payload, {}]
    file_source = write_jsonl(tmp_path / "source.jsonl", values)
    memory_source = InMemorySource(values)
    other_service = SubmissionService(InMemorySubmissionRepository())

    summary = import_source(file_source, service)

    assert summary == import_source(memory_source, other_service)
    assert isinstance(summary, ImportSummary)
    assert summary.accepted == summary.duplicate == [payload["submission_id"]]
    assert [(error["line_no"], error["code"]) for error in summary.errors] == [
        (3, "schema_error"),
    ]


@pytest.mark.parametrize("exit_mode", ["complete", "break", "exception"])
def test_jsonl_source_closes_file(tmp_path, monkeypatch, exit_mode):
    path = tmp_path / "source.jsonl"
    source = write_jsonl(path, [{}, {}])
    opened = []
    original_open = Path.open

    def track_open(self, *args, **kwargs):
        handle = original_open(self, *args, **kwargs)
        if self == path:
            opened.append(handle)
        return handle

    monkeypatch.setattr(Path, "open", track_open)
    failure = RuntimeError("consumer failure")

    def read():
        with source.open() as records:
            assert len(opened) == 1
            assert opened[0].mode == "rb"
            assert not opened[0].closed
            for _ in records:
                if exit_mode == "break":
                    break
                if exit_mode == "exception":
                    raise failure

    if exit_mode == "exception":
        with pytest.raises(RuntimeError) as caught:
            read()
        assert caught.value is failure
    else:
        read()
    assert opened[0].closed


def test_missing_file_raises_before_iteration(tmp_path):
    source = JSONLSource(tmp_path / "missing.jsonl")

    with pytest.raises(OSError), source.open():
        pytest.fail("The source opened a missing file")


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_blank_line_is_invalid_json_and_reading_continues(tmp_path, line_end):
    path = tmp_path / "source.jsonl"
    path.write_bytes(line_end.join((b"{}", b"", b"null", b"")))

    with JSONLSource(path).open() as records:
        first, blank, last = records

    assert first == SourceRecord(1, {})
    assert blank.line_no == 2
    assert blank.error is not None
    assert blank.error.code == "invalid_json"
    assert last == SourceRecord(3, None)


@pytest.mark.parametrize("exit_mode", ["complete", "break", "exception"])
def test_caller_owns_text_stream(exit_mode):
    class StreamSource:
        def __init__(self, stream):
            self.stream = stream

        def _records(self):
            for line_no, line in enumerate(self.stream, start=1):
                try:
                    raw = decode_json(line)
                except SubmissionError as error:
                    yield SourceRecord(line_no, error=error)
                else:
                    yield SourceRecord(line_no, raw=raw)

        @contextmanager
        def open(self):
            yield self._records()

    def consume(source: SubmissionSource):
        with source.open() as records:
            assert next(records) == SourceRecord(1, {})
            if exit_mode == "complete":
                assert list(records) == [SourceRecord(2, None)]
            if exit_mode == "exception":
                raise RuntimeError("consumer failure")

    with StringIO("{}\nnull\n") as stream:
        if exit_mode == "exception":
            with pytest.raises(RuntimeError, match="consumer failure"):
                consume(StreamSource(stream))
        else:
            consume(StreamSource(stream))
        assert not stream.closed
    assert stream.closed

from dataclasses import replace
from pathlib import Path

import pytest

from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.models import AnalysisContext, Assignment
from school_lab.similarity.analyzer import TokenJaccardAnalyzer
from school_lab.similarity.models import SimilarityConfig
from school_lab.sources import JSONLSource

CTX = AnalysisContext(Assignment("assignment-01", "from typing import Iterable\n", ()))


@pytest.fixture
def service():
    app = build_application("index")
    import_source(
        JSONLSource(Path(__file__).parents[1] / "data/lab2/submissions.jsonl"),
        app.submission_service,
    )
    app.similarity_service.prepare_assignment(CTX)
    return app.similarity_service


def test_candidates(service):
    index = service.search
    query = service.repository.get("sub-001")
    ids = [s.submission_id for s in index.candidates(query)]
    assert ids == sorted(set(ids))
    assert {"sub-002", "sub-003", "sub-007"} <= set(ids)
    assert set(ids).isdisjoint({"sub-001", "sub-012", "sub-037", "sub-008", "sub-009"})
    for sid in ("sub-008", "sub-009"):
        assert not list(index.candidates(service.repository.get(sid)))


def test_refresh(service):
    index = service.search
    item = replace(
        service.repository.get("sub-001"), submission_id="aaa", student_id="new"
    )
    service.repository.add_if_absent(item)
    with pytest.raises(RuntimeError):
        list(index.candidates(item))
    service.prepare_assignment(CTX)
    assert service.top_k("sub-001", CTX, 1)[0].right_submission_id == "aaa"
    service.prepare_assignment(
        AnalysisContext(replace(CTX.assignment, allowed_template=item.code))
    )
    assert not list(index.candidates(item))

    service.analyzer = TokenJaccardAnalyzer(SimilarityConfig(n=2))
    service.prepare_assignment(CTX)
    assert index.postings
    assert all(len(feature) == 2 for feature in index.postings)
    assert item in index.candidates(service.repository.get("sub-001"))


def test_refresh_extracts_only_new_submission(service, monkeypatch):
    extracted = []
    extract = service.analyzer.extract_features

    def track(item, template):
        extracted.append(item.submission_id)
        return extract(item, template)

    monkeypatch.setattr(service.analyzer, "extract_features", track)
    original = service.repository.get("sub-001")
    service.repository.add_if_absent(original)
    service.repository.add_if_absent(
        replace(original, submission_id="other", assignment_id="assignment-02")
    )
    service.prepare_assignment(CTX)
    assert extracted == []
    service.repository.add_if_absent(
        replace(original, submission_id="copy", student_id="new")
    )
    service.prepare_assignment(CTX)
    assert extracted == ["copy"]


def test_index_returns_only_matches(service):
    assert service.top_k("sub-009", CTX, 3) == []
    hits = service.top_k("sub-001", CTX, 100)
    assert 0 < len(hits) < 100
    assert all(hit.result.score > 0 for hit in hits)


def test_search_uses_prepared_index_without_repository_scan(service, monkeypatch):
    def unexpected_scan(assignment_id):
        pytest.fail(f"Повторный обход репозитория для {assignment_id}")

    monkeypatch.setattr(service.repository, "iter_by_assignment", unexpected_scan)
    assert service.top_k("sub-001", CTX)
    assert list(service.compare_assignment(CTX))

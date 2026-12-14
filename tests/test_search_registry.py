import pytest

from school_lab.application import build_application
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.similarity.retrieval import (
    FullScanCandidates,
    InvertedIndexCandidates,
    SearchRegistry,
)


def test_custom_search_registration():
    class CustomSearch(FullScanCandidates):
        pass

    registry = SearchRegistry()
    registry.register("custom", CustomSearch)
    repository = InMemorySubmissionRepository()
    search = registry.create("custom", repository)
    assert isinstance(search, CustomSearch)
    assert search.repository is repository


@pytest.mark.parametrize(
    "name, strategy", [("full", FullScanCandidates), ("index", InvertedIndexCandidates)]
)
def test_application_search(name, strategy):
    first = build_application(search=name)
    second = build_application(search=name)
    assert first.similarity_service.search is not second.similarity_service.search
    assert isinstance(first.similarity_service.search, strategy)
    assert first.similarity_service.search.repository is first.repository
    assert second.similarity_service.search.repository is second.repository


def test_invalid_search_registration():
    registry = SearchRegistry()
    registry.register("custom", FullScanCandidates)
    for name in ("", "  ", "custom"):
        with pytest.raises(ValueError):
            registry.register(name, FullScanCandidates)


def test_unknown_search():
    with pytest.raises(ValueError, match="Неизвестная стратегия missing"):
        build_application("missing")

from dataclasses import replace
from pathlib import Path
from unittest.mock import call, create_autospec

import pytest

from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.errors import AnalysisFailure
from school_lab.models import AnalysisContext, Assignment, Evidence
from school_lab.similarity.analyzer import SimilarityAnalyzer, TokenJaccardAnalyzer
from school_lab.similarity.cache import FeatureCache
from school_lab.similarity.models import (
    PairResult,
    SimilarityConfig,
    SubmissionFeatures,
)
from school_lab.similarity.retrieval import (
    CandidateSearch,
    FullScanCandidates,
    SearchRegistry,
)
from school_lab.similarity.service import SimilarityService
from school_lab.sources import JSONLSource

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "lab2"
CTX = AnalysisContext(Assignment("assignment-01", "from typing import Iterable\n", ()))


@pytest.fixture
def app():
    app = build_application()
    summary = import_source(
        JSONLSource(DATA / "submissions.jsonl"), app.submission_service
    )
    assert len(summary.accepted) == 44 and not summary.errors
    return app


def test_known_pairs(app):
    compare = app.similarity_service.compare
    for right in ("sub-002", "sub-007"):
        report = compare(
            left_submission_id="sub-001", right_submission_id=right, context=CTX
        )
        assert report.analyzer_id == "token-jaccard"
        result = report.result
        assert result.score == 1 and result.status == "ok"
        assert result.template_evidence == (
            Evidence("sub-001", "code", 1, 1),
            Evidence(right, "code", 1, 1),
        )
        assert len(result.evidence) == 3
    assert compare("sub-001", "sub-003", CTX).result.score < 1
    assert compare("sub-004", "sub-006", CTX).result.score < 1
    assert compare("sub-001", "sub-009", CTX).result.score == 0
    error = compare("sub-008", "sub-009", CTX).result
    assert (
        error.status == "invalid_source" and error.score is None and not error.evidence
    )
    assert "sub-008" in error.explanation


def test_configured_evidence_limit(app):
    service = app.similarity_service
    original = service.compare("sub-001", "sub-002", CTX)
    for limit in (0, 1, 5):
        service.analyzer = TokenJaccardAnalyzer(SimilarityConfig(evidence_limit=limit))
        report = service.compare("sub-001", "sub-002", CTX)
        assert len(report.result.evidence) == limit
        assert report.result.score == original.result.score
        assert report.result.template_evidence == original.result.template_evidence
        assert report.config_hash != original.config_hash
    with pytest.raises(ValueError):
        SimilarityConfig(evidence_limit=-1)


def test_empty_template_and_invalid(app):
    item = app.repository.get("sub-009")
    for sid, code in [("empty", ""), ("template", CTX.assignment.allowed_template)]:
        app.submission_service.accept(
            replace(item, submission_id=sid, student_id=sid, code=code)
        )
    result = app.similarity_service.compare("empty", "template", CTX).result
    assert result.status == "insufficient_data" and result.score is None
    assert result.template_evidence == (Evidence("template", "code", 1, 1),)
    assert "template" not in {
        p.right_submission_id for p in app.similarity_service.top_k("empty", CTX, 100)
    }


@pytest.mark.parametrize("other", ["sub-001", "sub-012", "sub-037", "unknown"])
def test_forbidden(app, other):
    with pytest.raises(AnalysisFailure):
        app.similarity_service.compare("sub-001", other, CTX)


def test_top_k_invalid_query(app):
    with pytest.raises(AnalysisFailure, match="sub-008: Некорректный Python"):
        app.similarity_service.top_k("sub-008", CTX)


def test_top_k(app):
    service = app.similarity_service
    with pytest.raises(ValueError):
        service.top_k("sub-001", CTX, 0)
    hits = service.top_k("sub-001", CTX, 100)
    assert len(hits) == 39
    assert [p.right_submission_id for p in hits[:2]] == ["sub-002", "sub-007"]
    assert hits == sorted(hits, key=lambda p: (-p.result.score, p.right_submission_id))
    assert {"sub-001", "sub-012", "sub-037", "sub-038", "sub-008"}.isdisjoint(
        p.right_submission_id for p in hits
    )
    new = replace(app.repository.get("sub-001"), submission_id="aaa", student_id="new")
    app.submission_service.accept(new)
    assert service.top_k("sub-001", CTX, 1)[0].right_submission_id == "aaa"


def test_all_pairs_and_evidence(app):
    seen = set()
    for pair in app.similarity_service.compare_assignment(CTX):
        key = frozenset((pair.left_submission_id, pair.right_submission_id))
        assert key not in seen and len(key) == 2
        seen.add(key)
        for match in pair.result.evidence:
            for loc, sid in [
                (match.left, pair.left_submission_id),
                (match.right, pair.right_submission_id),
            ]:
                assert loc.submission_id == sid
                code = app.repository.get(sid).code
                assert 1 <= loc.start_line <= loc.end_line <= len(code.splitlines())
                assert all(
                    excluded.end_line < loc.start_line
                    or excluded.start_line > loc.end_line
                    for excluded in pair.result.template_evidence
                    if excluded.submission_id == sid
                )
    assert len(seen) == 42 * 41 // 2 - 1


def test_compare_reuses_cached_features(app, monkeypatch):
    service = app.similarity_service
    pair = service.compare("sub-001", "sub-002", CTX)

    def unexpected_extraction(*args):
        pytest.fail("Повторная токенизация при неизменных сдачах и конфигурации")

    monkeypatch.setattr(TokenJaccardAnalyzer, "extract_features", unexpected_extraction)
    assert service.compare("sub-001", "sub-002", CTX) == pair


@pytest.fixture
def search_registry():
    registry = SearchRegistry()
    registry.register("full", FullScanCandidates)
    return registry


def test_service_uses_injected_analyzer(app, search_registry):
    analyzer = create_autospec(SimilarityAnalyzer, instance=True, spec_set=True)
    analyzer.config = SimilarityConfig(method="test", version="2")
    left = SubmissionFeatures("sub-001", ())
    right = SubmissionFeatures("sub-002", ())
    analyzer.extract_features.side_effect = [left, right]
    analyzer.compare_features.return_value = PairResult("ok", 0.25, "Тест", (), ())
    service = SimilarityService(
        app.repository,
        cache=app.similarity_service.cache,
        search_registry=search_registry,
        search="full",
        analyzer=analyzer,
    )

    report = service.compare("sub-001", "sub-002", CTX)

    template = CTX.assignment.allowed_template
    assert analyzer.extract_features.call_args_list == [
        call(app.repository.get("sub-001"), template),
        call(app.repository.get("sub-002"), template),
    ]
    analyzer.compare_features.assert_called_once_with(left, right)
    assert report.result is analyzer.compare_features.return_value
    assert (report.analyzer_id, report.analyzer_version) == ("test", "2")
    assert report.config_hash == service.cache.config_hash(CTX, analyzer.config)
    assert (
        service.cache.get(app.repository.get("sub-001"), CTX, analyzer.config) is left
    )


def test_service_uses_injected_search(app, search_registry):
    search = create_autospec(CandidateSearch, instance=True, spec_set=True)
    query = app.repository.get("sub-001")
    other = app.repository.get("sub-003")
    search.candidates.return_value = [other]
    search.pairs.return_value = [(query, other)]
    search_registry.register("mock", lambda repository: search)
    service = SimilarityService(
        app.repository,
        cache=app.similarity_service.cache,
        search_registry=search_registry,
        search="mock",
        analyzer=app.similarity_service.analyzer,
    )

    expected = service.compare("sub-001", "sub-003", CTX)
    assert service.top_k("sub-001", CTX) == [expected]
    assert list(service.compare_assignment(CTX)) == [expected]
    search.prepare.assert_not_called()
    search.candidates.assert_called_once_with(query)
    search.pairs.assert_called_once_with(CTX.assignment.assignment_id)


def test_service_uses_injected_cache(app, search_registry):
    cache = create_autospec(FeatureCache, instance=True, spec_set=True)
    cache.config_hash.return_value = "test-digest"
    cache.get.return_value = None
    service = SimilarityService(
        app.repository,
        cache=cache,
        search_registry=search_registry,
        search="full",
        analyzer=app.similarity_service.analyzer,
    )

    report = service.compare("sub-001", "sub-002", CTX)

    assert report.config_hash == "test-digest"
    assert report.result.score == 1
    assert cache.get.call_count == cache.put.call_count == 2
    for read, write in zip(
        cache.get.call_args_list, cache.put.call_args_list, strict=True
    ):
        assert read.args == write.args[:3]
        assert write.args[3].submission_id == read.args[0].submission_id


def test_index_equivalence(app):
    other = build_application("index")
    import_source(JSONLSource(DATA / "submissions.jsonl"), other.submission_service)
    full = app.similarity_service
    index = other.similarity_service
    index.prepare_assignment(CTX)
    expected = [p for p in full.compare_assignment(CTX) if p.result.score]
    assert list(index.compare_assignment(CTX)) == expected
    for sid in ("sub-001", "sub-009"):
        hits = index.top_k(sid, CTX, 100)
        assert hits == [p for p in full.top_k(sid, CTX, 100) if p.result.score]


@pytest.mark.parametrize("method", ["full", "index"])
def test_decision_without_retokenizing(method, monkeypatch):
    app = build_application(method, threshold=None)
    import_source(JSONLSource(DATA / "submissions.jsonl"), app.submission_service)
    service = app.similarity_service
    service.prepare_assignment(CTX)
    before = service.compare("sub-013", "sub-015", CTX)
    assert before.review_required is None
    monkeypatch.setattr(
        TokenJaccardAnalyzer,
        "extract_features",
        lambda *args: pytest.fail("re-tokenized"),
    )
    service.threshold = before.result.score
    after = service.compare("sub-013", "sub-015", CTX)
    assert after == replace(before, review_required=True)
    assert after.config_hash == service.cache.config_hash(CTX, service.analyzer.config)
    service.threshold = 0.6
    assert service.compare("sub-013", "sub-015", CTX).review_required is False
    assert service.compare("sub-008", "sub-009", CTX).review_required is None
    service.prepare_assignment(CTX)


def test_index_split_isolation(app):
    import json

    split = json.loads((DATA / "split.json").read_text())
    origins = [
        json.loads(line)
        for line in (DATA / "provenance.jsonl").read_text().splitlines()
    ]
    indexed = []
    for name in ("validation", "test"):
        isolated = build_application("index")
        ids = {
            row["submission_id"] for row in origins if row["family_id"] in split[name]
        }
        for sid in ids:
            isolated.submission_service.accept(app.repository.get(sid))
        service = isolated.similarity_service
        service.prepare_assignment(CTX)
        indexed.append(set().union(*service.search.postings.values()))
        assert indexed[-1] == ids
    assert indexed[0].isdisjoint(indexed[1])


@pytest.mark.parametrize("search", ["full", "index"])
def test_similarity_analysis_report(search):
    app = build_application(search=search)
    import_source(JSONLSource(DATA / "submissions.jsonl"), app.submission_service)

    report = app.analysis_service.run("sub-001", "token-jaccard", CTX)

    assert report.review_required
    assert len(report.findings) == 3
    app.similarity_service.prepare_assignment(CTX)
    pairs = app.similarity_service.top_k("sub-001", CTX)
    for finding, pair in zip(report.findings, pairs, strict=True):
        assert finding.kind == "similarity"
        assert finding.score == pair.result.score
        assert pair.right_submission_id in finding.explanation
        assert finding.evidence == tuple(m.left for m in pair.result.evidence)
    assert report.findings[0].evidence


def test_similarity_analysis_without_candidates_and_threshold(app):
    local = build_application(search="index", threshold=None)
    local.submission_service.accept(app.repository.get("sub-001"))
    report = local.analysis_service.run("sub-001", "token-jaccard", CTX)
    assert report.findings == ()
    assert not report.review_required

    local.submission_service.accept(app.repository.get("sub-002"))
    report = local.analysis_service.run("sub-001", "token-jaccard", CTX)
    assert report.findings[0].score == 1
    assert not report.review_required


def test_similarity_adapter_rejects_changed_submission(app):
    adapter = app.analysis_service.registry.create("token-jaccard")
    changed = replace(app.repository.get("sub-001"), code="pass")
    with pytest.raises(AnalysisFailure, match="Версия сдачи"):
        adapter.analyze(changed, CTX)


def test_similarity_analysis_invalid_query(app):
    report = app.analysis_service.run("sub-008", "token-jaccard", CTX)
    (finding,) = report.findings
    assert finding.kind == "processing_error"
    assert finding.score is None
    assert finding.evidence == ()
    assert "Некорректный Python" in finding.explanation
    assert not report.review_required


def test_similarity_analysis_propagates_service_failure(app, monkeypatch):
    def fail(*args):
        raise AnalysisFailure("Сбой поиска")

    monkeypatch.setattr(type(app.similarity_service), "top_k", fail)
    with pytest.raises(AnalysisFailure, match="Сбой поиска"):
        app.analysis_service.run("sub-001", "token-jaccard", CTX)

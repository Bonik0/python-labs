import tokenize
from dataclasses import replace
from itertools import product

import pytest

from school_lab.application import build_application
from school_lab.dto import SubmissionInput
from school_lab.models import AnalysisContext, Assignment
from school_lab.similarity.analyzer import TokenJaccardAnalyzer
from school_lab.similarity.cache import InMemoryFeatureCache
from school_lab.similarity.comparison import jaccard
from school_lab.similarity.models import SimilarityConfig
from school_lab.similarity.tokens import source_tokens


@pytest.fixture
def submission(payload):
    return SubmissionInput.model_validate(payload).to_domain()


@pytest.fixture
def analyzer():
    return TokenJaccardAnalyzer(SimilarityConfig())


def test_jaccard():
    sets = [frozenset(), frozenset("abc"), frozenset("bcd"), frozenset("z")]
    assert jaccard(sets[0], sets[0]) is None
    assert jaccard(sets[0], sets[1]) == 0
    assert jaccard(sets[1], sets[2]) == 0.5
    assert jaccard(sets[1], sets[3]) == 0
    assert jaccard(sets[1], sets[1]) == 1
    for a, b in product(sets, repeat=2):
        score = jaccard(a, b)
        assert score == jaccard(b, a)
        assert score is None or 0 <= score <= 1


def test_evidence_limit(submission, analyzer):
    template = "from typing import Iterable"
    left = analyzer.extract_features(submission, template)
    right = analyzer.extract_features(
        replace(submission, submission_id="copy"), template
    )
    default = analyzer.compare_features(left, right)
    assert len(default.evidence) == 3
    for limit in (0, 1, 5, len(left.features) + 1):
        configured = TokenJaccardAnalyzer(
            replace(analyzer.config, evidence_limit=limit)
        )
        result = configured.compare_features(left, right)
        assert len(result.evidence) == min(limit, len(left.features))
        assert replace(result, evidence=default.evidence) == default


def test_token_types():
    assert [t.value for t in source_tokens('x = "1" # comment\n')] == [
        ("NAME", "x"),
        ("OP", "="),
        ("STRING", '"1"'),
    ]


@pytest.mark.parametrize("code", ["", "# comment", "pass", "x", " \n"])
def test_short(submission, analyzer, code):
    result = analyzer.extract_features(replace(submission, code=code), "")
    assert not result.features and result.error is None


def test_configured_window_size(submission):
    analyzer = TokenJaccardAnalyzer(SimilarityConfig(n=2))
    result = analyzer.extract_features(replace(submission, code="x = 1"), "")
    assert len(result.features) == 2
    assert all(len(feature) == 2 for feature in result.features)


def test_windows_and_repetitions(submission, analyzer):
    result = analyzer.extract_features(
        replace(submission, code="x = a + b\nx=a+b\n"), ""
    )
    assert sum(map(len, result.occurrences.values())) == 8
    assert len(result.features) == 5
    key = (("NAME", "x"), ("OP", "="), ("NAME", "a"))
    assert [o.start_line for o in result.occurrences[key]] == [1, 2]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_template_without_bridging(submission, analyzer, newline):
    code = newline.join(["x=1", "a=1", "b=2", "y=2", "a=1", "b=2"])
    result = analyzer.extract_features(replace(submission, code=code), "a=1\nb=2\n")
    assert result.template_ranges == ((2, 3), (5, 6))
    assert [
        (o.start_line, o.end_line) for rows in result.occurrences.values() for o in rows
    ] == [(1, 1), (4, 4)]


def test_partial_multiline_token(submission, analyzer):
    code = 'x = """abc\nexcluded\ndef"""\ny = 2'
    result = analyzer.extract_features(replace(submission, code=code), "excluded")
    assert len(result.features) == 1
    assert next(iter(result.occurrences.values()))[0].start_line == 4


def test_token_error_discards_partial_features(submission, analyzer, monkeypatch):
    original = tokenize.generate_tokens

    def broken(readline):
        yield from original(readline)
        raise tokenize.TokenError("broken", (1, 1))

    monkeypatch.setattr(tokenize, "generate_tokens", broken)
    result = analyzer.extract_features(submission, "")
    assert result.submission_id == submission.submission_id
    assert result.error and not result.features


def test_cache(submission, analyzer):
    cache = InMemoryFeatureCache()
    context = AnalysisContext(Assignment(submission.assignment_id, "", ()))
    config = analyzer.config
    assert cache.get(submission, context, config) is None
    result = analyzer.extract_features(submission, "")
    cache.put(submission, context, config, result)
    assert cache.get(submission, context, config) is result
    assert cache.get(replace(submission, code="x=2"), context, config) is None
    assert cache.get(submission, context, replace(config, n=4)) is None
    assert cache.get(submission, replace(context, config_version="2"), config) is None


def test_service_cache_keys(submission):
    app = build_application()
    app.submission_service.accept(submission)
    service = app.similarity_service
    ctx = AnalysisContext(Assignment(submission.assignment_id, "", ()))
    cache = service.cache

    def cached(context):
        return cache.get(submission, context, service.analyzer.config)

    config = service.analyzer.config
    service.prepare_assignment(ctx)
    result = cached(ctx)
    assert result is not None and result.features
    for changed in [
        replace(config, n=4),
        replace(config, version="2"),
        replace(config, template_policy="v2"),
    ]:
        service.analyzer = TokenJaccardAnalyzer(changed)
        service.prepare_assignment(ctx)
        updated = cached(ctx)
        assert updated is not None and updated is not result

    service.analyzer = TokenJaccardAnalyzer(config)
    new_context = AnalysisContext(
        replace(ctx.assignment, allowed_template=submission.code)
    )
    service.prepare_assignment(new_context)
    updated = cached(new_context)
    assert updated is not None and not updated.features
    assert cached(ctx) is result


def test_recursion_error_returns_empty_index(submission, analyzer, monkeypatch):
    def too_deep(source):
        raise RecursionError

    monkeypatch.setattr("school_lab.similarity.tokens.source_tokens", too_deep)
    result = analyzer.extract_features(submission, "")
    assert result.submission_id == submission.submission_id
    assert result.error == "Превышена допустимая глубина синтаксического дерева"
    assert not result.occurrences
    with pytest.raises(TypeError):
        result.occurrences[()] = ()


def test_unexpected_value_error_propagates(submission, analyzer, monkeypatch):
    def broken(source):
        raise ValueError("unexpected")

    monkeypatch.setattr("school_lab.similarity.tokens.source_tokens", broken)
    with pytest.raises(ValueError, match="unexpected"):
        analyzer.extract_features(submission, "")


@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
@pytest.mark.parametrize("separator", ["\f", "\u2028"])
def test_template_uses_python_line_numbers(submission, analyzer, newline, separator):
    template = "from typing import Iterable"

    def extract(sid, statement):
        code = newline.join([f"# header{separator}more", template, statement])
        item = replace(submission, submission_id=sid, code=code)
        features = analyzer.extract_features(item, template)
        assert features.template_ranges == ((2, 2),)
        assert len(features.features) == 1
        assert next(iter(features.occurrences.values()))[0].start_line == 3
        return features

    result = analyzer.compare_features(extract("a", "x = 1"), extract("b", "y = 2"))
    assert result.score == 0
    assert not result.evidence

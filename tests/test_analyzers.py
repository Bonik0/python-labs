from dataclasses import asdict, replace
from datetime import datetime, timedelta
from uuid import UUID

import pytest

from school_lab.analyzers import (
    AnalyzerRegistry,
    DeclarationAnalyzer,
    LengthAnalyzer,
    TemplateAnalyzer,
    make_report,
    nonempty_line_numbers,
    template_ranges,
    validate_report,
)
from school_lab.backend import accept_payload
from school_lab.errors import AnalysisFailure
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    Assignment,
    Evidence,
    Finding,
)
from school_lab.services import AnalysisService


class MissingExplanationAnalyzer:
    analyzer_id = "missing-explanation"
    analyzer_version = "1.0"

    def analyze(self, submission, context):
        findings = ()
        if not submission.text.strip() and submission.code.strip():
            findings = (
                Finding("rubric_feedback", None, (), "Добавьте пояснение к коду."),
            )
        return make_report(
            submission, context, self.analyzer_id, self.analyzer_version, findings
        )


@pytest.fixture
def submission(payload, service):
    return accept_payload(
        payload | {"text": "\n a \n \n b\n", "code": "\na\nb\n"}, service
    ).submission


@pytest.fixture
def context(submission):
    return AnalysisContext(Assignment(submission.assignment_id, "a\nb\n", ("solve",)))


@pytest.mark.parametrize(
    "factory",
    [LengthAnalyzer, TemplateAnalyzer, DeclarationAnalyzer, MissingExplanationAnalyzer],
)
def test_analyzer_contract(factory, submission, context):
    analyzer = factory()
    before = asdict(submission)
    first = analyzer.analyze(submission, context)
    second = analyzer.analyze(submission, context)

    for report in (first, second):
        validate_report(report, submission, context)
        assert report.analyzer_id == analyzer.analyzer_id
        assert report.analyzer_version == analyzer.analyzer_version
        assert UUID(report.report_id).version == 4
        assert datetime.fromisoformat(report.created_at).utcoffset() == timedelta(0)
        assert report.submission_hash == submission_hash(submission)
        assert report.config_hash == stable_hash(context.config_payload())
    assert first.findings == second.findings
    assert first.report_id != second.report_id
    assert asdict(submission) == before


def test_length_counts_original_lines(submission, context):
    assert nonempty_line_numbers("\n a \n\n b\n") == (2, 4)
    changed = replace(submission, code="a\n")
    (finding,) = LengthAnalyzer().analyze(changed, context).findings
    assert finding.kind == "rubric_feedback"
    assert finding.score is None
    assert "text=2" in finding.explanation and "code=1" in finding.explanation
    assert finding.evidence == tuple(
        Evidence(changed.submission_id, field, line, line)
        for field, line in (("text", 2), ("text", 4), ("code", 1))
    )


@pytest.mark.parametrize(
    ("code", "template", "expected"),
    [
        ("a\nb\na\nb\n", "a\nb\n", ((1, 2), (3, 4))),
        ("\na\nb\n", "a\nb\n", ((2, 3),)),
        ("a\n b\n", "a\nb\n", ()),
        ("aa\nb\n", "a\nb\n", ()),
        ("import math\n# start\nx = 1\n", "import math\n# start\n", ((1, 2),)),
        ("a\na\na\n", "a\na", ((1, 2), (2, 3))),
        ("a\n", "", ()),
        (" \n", " \n", ()),
    ],
)
def test_template_ranges_and_report(submission, context, code, template, expected):
    assert template_ranges(code, template) == expected
    submission = replace(submission, code=code)
    context = replace(
        context, assignment=replace(context.assignment, allowed_template=template)
    )
    (finding,) = TemplateAnalyzer().analyze(submission, context).findings
    assert finding.kind == "similarity"
    assert finding.score is None
    assert finding.evidence == tuple(
        Evidence(submission.submission_id, "code", start, end)
        for start, end in expected
    )
    if expected:
        assert "разрешённые совпадения" in finding.explanation


@pytest.mark.parametrize(
    ("used", "verified", "needs_review"),
    [
        (False, False, False),
        (True, True, False),
        (True, False, True),
    ],
)
def test_declaration_review(submission, context, used, verified, needs_review):
    tool, purpose = ("Учебный инструмент", "обзор") if used else (None, None)
    declaration = AIDeclaration(used, tool, purpose, verified)
    report = DeclarationAnalyzer().analyze(
        replace(submission, ai_declaration=declaration), context
    )
    (finding,) = report.findings
    assert finding.kind == "rubric_feedback"
    assert finding.score is None
    assert report.review_required is needs_review
    if used:
        assert tool in finding.explanation and purpose in finding.explanation


@pytest.mark.parametrize(("tool", "purpose"), [(None, "обзор"), ("инструмент", " ")])
def test_declaration_rejects_missing_details(submission, context, tool, purpose):
    submission = replace(
        submission, ai_declaration=AIDeclaration(True, tool, purpose, True)
    )
    with pytest.raises(AnalysisFailure):
        DeclarationAnalyzer().analyze(submission, context)


@pytest.fixture
def report(submission, context):
    return TemplateAnalyzer().analyze(submission, context)


@pytest.mark.parametrize(
    "score", [True, float("nan"), 1.5, -0.5, float("inf"), 10**500]
)
def test_invalid_scores(report, submission, context, score):
    bad_report = replace(report, findings=(replace(report.findings[0], score=score),))
    with pytest.raises(AnalysisFailure, match="score"):
        validate_report(bad_report, submission, context)


@pytest.mark.parametrize(
    "change",
    [
        {"start_line": 0},
        {"start_line": 3, "end_line": 2},
        {"end_line": 4},
        {"field": "student_id"},
        {"start_line": True},
        {"submission_id": "other"},
    ],
)
def test_invalid_evidence(report, submission, context, change):
    evidence = replace(report.findings[0].evidence[0], **change)
    bad_report = replace(
        report, findings=(replace(report.findings[0], evidence=(evidence,)),)
    )
    with pytest.raises(AnalysisFailure):
        validate_report(bad_report, submission, context)


@pytest.mark.parametrize(
    "change",
    [
        {"submission_id": "other"},
        {"submission_hash": "wrong"},
        {"config_hash": "wrong"},
        {"analyzer_id": ""},
        {"analyzer_version": 1},
        {"report_id": " "},
        {"review_required": 1},
        {"created_at": "2026-01-01T10:00:00"},
        {"created_at": "bad"},
        {"findings": None},
        {"findings": ("invalid",)},
    ],
)
def test_invalid_report_metadata(report, submission, context, change):
    with pytest.raises(AnalysisFailure):
        validate_report(replace(report, **change), submission, context)


@pytest.mark.parametrize(
    "change", [{"kind": "other"}, {"explanation": " "}, {"evidence": None}]
)
def test_invalid_finding(report, submission, context, change):
    bad_report = replace(report, findings=(replace(report.findings[0], **change),))
    with pytest.raises(AnalysisFailure):
        validate_report(bad_report, submission, context)


def test_config_hash_changes_with_version_and_template(submission, context, report):
    contexts = (
        replace(context, config_version="2"),
        replace(
            context, assignment=replace(context.assignment, allowed_template="a\n b")
        ),
    )
    for changed in contexts:
        updated = TemplateAnalyzer().analyze(submission, changed)
        assert updated.config_hash != report.config_hash
        assert updated.submission_hash == report.submission_hash


def test_registry_versions_without_creating_analyzer():
    def factory():
        pytest.fail("Запрос версии вызвал фабрику")

    registry = AnalyzerRegistry()
    versions = registry.versions()
    registry.register("length", LengthAnalyzer, version="other")
    registry.register("explicit", factory, version="2.3")
    registry.register("unversioned", factory)
    assert versions == {
        "length": "other",
        "explicit": "2.3",
        "unversioned": None,
    }
    assert "missing" not in versions
    with pytest.raises(TypeError):
        versions["length"] = "changed"


def test_registry():
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    assert registry.versions()["length"] == LengthAnalyzer.analyzer_version
    assert isinstance(registry.create("length"), LengthAnalyzer)
    assert registry.create("length") is not registry.create("length")
    for name in (" ", "length"):
        with pytest.raises(AnalysisFailure):
            registry.register(name, LengthAnalyzer)
    with pytest.raises(AnalysisFailure, match="Неизвестный"):
        registry.create("missing")
    registry.register("wrong-id", LengthAnalyzer)
    with pytest.raises(AnalysisFailure, match="analyzer_id"):
        registry.create("wrong-id")


@pytest.mark.parametrize(
    "change",
    [{"analyzer_version": "wrong"}, {"analyzer_id": "wrong"}, None],
    ids=["version", "id", "invalid-type"],
)
def test_service_rejects_bad_analyzer_result(submission, context, service, change):
    class BadAnalyzer(LengthAnalyzer):
        def analyze(self, submission, context):
            if change is None:
                return {}
            return replace(super().analyze(submission, context), **change)

    registry = AnalyzerRegistry()
    registry.register("length", BadAnalyzer)
    with pytest.raises(AnalysisFailure):
        AnalysisService(service.repository, registry).run(
            submission.submission_id, "length", context
        )


@pytest.mark.parametrize("when", ["create", "analyze"])
def test_service_preserves_submission_and_propagates_failure(
    submission, context, service, when
):
    failure = RuntimeError("test failure")
    before = asdict(submission)
    digest = submission_hash(submission)

    class BrokenAnalyzer(LengthAnalyzer):
        def analyze(self, submission, context):
            raise failure

    def factory():
        if when == "create":
            raise failure
        return BrokenAnalyzer()

    registry = AnalyzerRegistry()
    registry.register("length", factory)
    with pytest.raises(RuntimeError) as caught:
        AnalysisService(service.repository, registry).run(
            submission.submission_id, "length", context
        )
    assert caught.value is failure
    saved = service.repository.get(submission.submission_id)
    assert asdict(saved) == before
    assert submission_hash(saved) == digest


def test_wrong_assignment_and_missing_submission(submission, context, service):
    registry = AnalyzerRegistry()
    registry.register("template", TemplateAnalyzer)
    analysis = AnalysisService(service.repository, registry)
    other = replace(
        context, assignment=replace(context.assignment, assignment_id="other")
    )
    with pytest.raises(AnalysisFailure, match="приёма"):
        analysis.run("missing", "template", context)
    with pytest.raises(AnalysisFailure, match="задания"):
        analysis.run(submission.submission_id, "template", other)


@pytest.mark.parametrize("factory", [LengthAnalyzer, TemplateAnalyzer])
def test_direct_analysis_rejects_wrong_assignment(factory, submission, context):
    other = replace(
        context, assignment=replace(context.assignment, assignment_id="other")
    )
    with pytest.raises(AnalysisFailure, match="заданию"):
        factory().analyze(submission, other)


def test_missing_explanation_analyzer(submission, context, service):
    registry = AnalyzerRegistry()
    registry.register("missing-explanation", MissingExplanationAnalyzer)
    analysis = AnalysisService(service.repository, registry)
    without_text = replace(submission, submission_id="no-text", text=" \n")
    service.accept(without_text)

    report = analysis.run(without_text.submission_id, "missing-explanation", context)
    assert report.findings == (
        Finding("rubric_feedback", None, (), "Добавьте пояснение к коду."),
    )
    assert (
        analysis.run(submission.submission_id, "missing-explanation", context).findings
        == ()
    )

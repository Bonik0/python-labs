import json
from dataclasses import asdict
from pathlib import Path

import pytest

from school_lab.analyzers import DeclarationAnalyzer, validate_report
from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.errors import AnalysisFailure
from school_lab.hashing import submission_hash
from school_lab.models import AnalysisContext, Assignment, ImportSummary
from school_lab.parsing import decode_json
from school_lab.sources import InMemorySource, JSONLSource

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.mark.parametrize("source_type", [JSONLSource, InMemorySource])
def test_public_corpus(source_type):
    app = build_application()
    records = json.loads((DATA / "assignments.json").read_text(encoding="utf-8"))
    assignments = {
        record["assignment_id"]: Assignment(
            assignment_id=record["assignment_id"],
            allowed_template=record["allowed_template"],
            requirements=tuple(record["requirements"]),
        )
        for record in records
    }
    assert assignments["assignment-01"].requirements == ("Наличие функции solve",)
    path = DATA / "submissions.jsonl"
    if source_type is InMemorySource:
        with path.open(encoding="utf-8") as file:
            source = InMemorySource([decode_json(line) for line in file])
    else:
        source = JSONLSource(path)

    initial = import_source(source, app.submission_service)
    assert initial.duplicate == []
    snapshots = {}
    for submission_id in initial.accepted:
        saved = app.repository.get(submission_id)
        assert saved is not None
        snapshots[submission_id] = (asdict(saved), submission_hash(saved))

    repeated = import_source(source, app.submission_service)
    assert repeated == ImportSummary(duplicate=initial.accepted)
    reports = []
    for submission_id in initial.accepted:
        saved = app.repository.get(submission_id)
        assert saved is not None
        context = AnalysisContext(assignments[saved.assignment_id])
        for analyzer in ("length", "template"):
            report = app.analysis_service.run(submission_id, analyzer, context)
            validate_report(report, saved, context)
            reports.append(report)
        current = app.repository.get(submission_id)
        assert (asdict(current), submission_hash(current)) == snapshots[submission_id]

    assert {
        "accepted": len(initial.accepted),
        "duplicate": len(repeated.duplicate),
        "reports": len(reports),
        "errors": len(initial.errors) + len(repeated.errors),
    } == {"accepted": 12, "duplicate": 12, "reports": 24, "errors": 0}
    assert len(app.repository) == 12


def test_optional_analyzer_and_isolated_builds(payload):
    app = build_application()
    app.analysis_service.registry.register("declaration", DeclarationAnalyzer)
    baseline = build_application()
    assert app.repository is not baseline.repository
    with pytest.raises(AnalysisFailure, match="Неизвестный"):
        baseline.analysis_service.registry.create("declaration")

    source = InMemorySource(
        [
            payload
            | {
                "ai_declaration": {
                    "used": True,
                    "tool": "Учебный инструмент",
                    "purpose": "обзор",
                    "verified_by_student": False,
                }
            }
        ]
    )
    summary = import_source(source, app.submission_service)
    (submission_id,) = summary.accepted
    assert len(baseline.repository) == 0
    saved = app.repository.get(submission_id)
    assert saved is not None
    assignment = Assignment(saved.assignment_id, allowed_template="", requirements=())
    context = AnalysisContext(assignment)
    report = app.analysis_service.run(submission_id, "declaration", context)
    assert report.analyzer_id == "declaration"
    assert report.review_required is True

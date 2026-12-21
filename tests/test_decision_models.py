from datetime import datetime

import pytest

from school_lab.db.models import DecisionRow
from school_lab.models import TeacherDecision, TeacherDecisionRecord


@pytest.mark.parametrize("rationale", [None, "Пояснение принято"])
def test_decision_record_round_trip(rationale):
    decision = TeacherDecision(
        report_id="report",
        teacher_id="teacher",
        outcome="no_issue",
        rationale=rationale,
    )
    record = TeacherDecisionRecord.model_validate(decision)
    row = DecisionRow(**record.model_dump())
    assert row.created_at == datetime.fromisoformat(decision.created_at)
    assert TeacherDecisionRecord.model_validate(row).to_domain() == decision

from unittest.mock import AsyncMock

import pytest

from school_lab.errors import InvalidDecisionError
from school_lab.repositories import DecisionRepository
from school_lab.services import DecisionService


@pytest.mark.asyncio
@pytest.mark.parametrize("rationale", [None, "", " \t\n"])
async def test_violation_requires_rationale_before_write(rationale):
    repo = AsyncMock(spec=DecisionRepository)
    with pytest.raises(InvalidDecisionError):
        await DecisionService(repo).create("r", "t", "policy_violation", rationale)
    repo.add.assert_not_awaited()


@pytest.mark.asyncio
async def test_service_creates_independent_decisions():
    repo = AsyncMock(spec=DecisionRepository)
    history = []

    def store(decision):
        history.append(decision)
        return decision

    repo.add.side_effect = store
    repo.list_by_report.return_value = history
    service = DecisionService(repo)
    for outcome, rationale in [
        ("no_issue", None),
        ("needs_clarification", None),
        ("policy_violation", "Нарушение подтверждено"),
    ]:
        decision = await service.create("r", "t", outcome, rationale)
        assert (decision.report_id, decision.teacher_id) == ("r", "t")
        assert (decision.outcome, decision.rationale) == (outcome, rationale)
    assert len({item.decision_id for item in history}) == 3
    assert await service.list_by_report("r") == history

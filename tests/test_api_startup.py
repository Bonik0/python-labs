import json
import logging
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI

from school_lab.api.auth import Principal
from school_lab.api.dependencies import load_tokens
from school_lab.api.utils import log_summary, recover
from school_lab.jobs.retry import RetryPolicy


def test_load_tokens_preserves_principals(monkeypatch):
    tokens = {
        "first": {"user_id": "s", "role": "student"},
        "second": {"user_id": "t", "role": "teacher", "assignment_ids": ["a"]},
    }
    monkeypatch.setenv("AUTH_TOKENS", json.dumps(tokens))
    assert load_tokens() == {
        "first": Principal("s", "student"),
        "second": Principal("t", "teacher", ("a",)),
    }


@pytest.mark.parametrize(
    "raw",
    [
        '{"private-token":{"role":"invalid"}}',
        '{"private-token":"private-token"}',
        '{"private-token":',
        '["private-token"]',
    ],
)
def test_invalid_tokens_are_hidden(monkeypatch, raw):
    monkeypatch.setenv("AUTH_TOKENS", raw)
    with pytest.raises((TypeError, ValueError)) as error:
        load_tokens()
    assert "private-token" not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("max_attempts", [1, 3])
async def test_recovery_respects_retry_limit(monkeypatch, caplog, max_attempts):
    app = FastAPI()
    app.state.initialized = False
    app.state.assignments = {}
    app.state.jobs = AsyncMock()
    app.state.jobs.recover_jobs.side_effect = ConnectionError("private-detail")
    sleep = AsyncMock()
    monkeypatch.setattr("school_lab.jobs.retry.sleep", sleep)

    retry = RetryPolicy(max_attempts=max_attempts)
    await recover(app, logging.getLogger("test.recovery"), retry=retry)

    assert app.state.jobs.recover_jobs.await_count == max_attempts
    assert sleep.await_count == max_attempts - 1
    assert not app.state.initialized
    assert "recovery_failed" in caplog.text
    assert "private-detail" not in caplog.text


@pytest.mark.asyncio
async def test_summary_skipped_before_initialization():
    app = FastAPI()
    app.state.initialized = False
    app.state.jobs = AsyncMock()

    await log_summary(app, logging.getLogger("test.summary"))

    app.state.jobs.summary.assert_not_awaited()

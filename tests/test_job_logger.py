import json
import logging

from school_lab.jobs.logger import JobLogger
from school_lab.jobs.models import AnalysisJob


def test_job_logger_uses_supplied_logger_and_attempt_number(caplog):
    logger = JobLogger(logging.getLogger("test.jobs"))
    job = AnalysisJob(
        job_id="job",
        submission_id="submission",
        submission_hash="digest",
        analyzer_id="length",
        config_hash="config",
        status="succeeded",
        attempt_no=7,
        created_at="2026-09-01T10:00:00+00:00",
        idempotency_key="private-key",
        started_at="2026-09-01T10:00:01+00:00",
        finished_at="2026-09-01T10:00:01.123450+00:00",
    )
    with caplog.at_level(logging.INFO, logger="test.jobs"):
        logger.log(job, "completed", 2, analyzer_version="1")

    (record,) = caplog.records
    assert record.name == "test.jobs"
    assert record.levelno == logging.INFO
    assert json.loads(record.getMessage()) == {
        "event": "completed",
        "correlation_id": "job",
        "job_id": "job",
        "attempt_no": 2,
        "cause": None,
        "status": "succeeded",
        "duration_ms": 123.45,
        "error_code": None,
        "analyzer_id": "length",
        "analyzer_version": "1",
    }

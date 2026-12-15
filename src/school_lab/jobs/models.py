from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

JobStatus = Literal[
    "queued", "running", "succeeded", "failed", "timed_out", "cancelled"
]


def utc_timestamp() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class AnalysisJob:
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    status: JobStatus
    attempt_no: int
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None

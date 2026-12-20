from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, PlainSerializer

AttemptStatus = Literal["running", "succeeded", "failed", "timed_out", "cancelled"]
JobStatus = Literal[
    "queued", "running", "succeeded", "failed", "timed_out", "cancelled"
]
Timestamp = Annotated[
    datetime,
    PlainSerializer(lambda value: value.isoformat(), return_type=str, when_used="json"),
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
    idempotency_key: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None

    @property
    def parameters(self) -> tuple[str, str, str]:
        return self.submission_hash, self.analyzer_id, self.config_hash


@dataclass(frozen=True, slots=True)
class JobAttempt:
    job_id: str
    attempt_no: int
    status: AttemptStatus
    started_at: str
    finished_at: str | None = None
    error_code: str | None = None


class JobRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    idempotency_key: str
    status: JobStatus
    attempt_no: int
    created_at: Timestamp
    started_at: Timestamp | None
    finished_at: Timestamp | None
    error_code: str | None

    def to_domain(self) -> AnalysisJob:
        return AnalysisJob(**self.model_dump(mode="json"))


class JobAttemptRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_id: str
    attempt_no: int
    status: AttemptStatus
    started_at: Timestamp
    finished_at: Timestamp | None
    error_code: str | None

    def to_domain(self) -> JobAttempt:
        return JobAttempt(**self.model_dump(mode="json"))


class JobSummary(TypedDict):
    statuses: dict[str, int]
    total_ms: float
    average_ms: float
    retries: int

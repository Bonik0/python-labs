from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_serializer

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
    idempotency_key: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None

    @property
    def parameters(self) -> tuple[str, str, str]:
        return self.submission_hash, self.analyzer_id, self.config_hash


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
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None

    @field_serializer("created_at", "started_at", "finished_at", when_used="json")
    def serialize_timestamp(self, value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    def to_domain(self) -> AnalysisJob:
        return AnalysisJob(**self.model_dump(mode="json"))

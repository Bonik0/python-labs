from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from school_lab.dto import NonemptyText, SubmissionInput
from school_lab.jobs.models import JobStatus
from school_lab.models import DecisionOutcome

RequestIdentifier = Annotated[NonemptyText, Field(max_length=255)]


class SubmissionRequest(SubmissionInput):
    submission_id: RequestIdentifier

    @field_validator("submission_id")
    @classmethod
    def check_path_segment(cls, value: str) -> str:
        if "/" in value or value in {".", ".."}:
            raise ValueError("ID сдачи не может содержать / или равняться . либо ..")
        return value

    @model_validator(mode="after")
    def check_postgres_text(self) -> Self:
        for model in (self, self.ai_declaration):
            for _, value in model:
                if isinstance(value, str) and "\x00" in value:
                    raise ValueError("Недопустимый нулевой символ")
        return self


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analyzer_id: Literal["length", "template", "token-jaccard"]
    idempotency_key: RequestIdentifier

    @field_validator("idempotency_key")
    @classmethod
    def check_idempotency_key(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Недопустимый нулевой символ")
        return value


class Receipt(BaseModel):
    status: Literal["accepted", "duplicate"]
    submission_id: str
    content_hash: str


class JobResponse(BaseModel):
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    status: JobStatus
    attempt_no: int
    created_at: str
    started_at: str | None
    finished_at: str | None
    error_code: str | None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: DecisionOutcome
    rationale: str | None = None

    @model_validator(mode="after")
    def check_rationale(self) -> Self:
        text = self.rationale or ""
        if "\x00" in text:
            raise ValueError("Недопустимый нулевой символ")
        return self


class StudentDecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    decision_id: str
    report_id: str
    outcome: DecisionOutcome
    rationale: str | None
    created_at: datetime


class TeacherDecisionResponse(StudentDecisionResponse):
    teacher_id: str

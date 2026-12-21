from dataclasses import asdict, dataclass, field
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, RootModel

from school_lab.errors import SubmissionError
from school_lab.jobs.models import Timestamp, utc_timestamp

DecisionOutcome = Literal["no_issue", "needs_clarification", "policy_violation"]


@dataclass(frozen=True, slots=True)
class AIDeclaration:
    used: bool
    tool: str | None
    purpose: str | None
    verified_by_student: bool


@dataclass(frozen=True, slots=True)
class Submission:
    schema_version: int
    submission_id: str
    student_id: str
    assignment_id: str
    submitted_at: str
    text: str
    code: str
    template_id: str | None
    ai_declaration: AIDeclaration


class SubmissionPayload(RootModel[Submission]):
    def to_domain(self) -> Submission:
        return self.root


@dataclass(frozen=True, slots=True)
class Acceptance:
    status: Literal["accepted", "duplicate"]
    submission: Submission
    content_hash: str

    @property
    def submission_id(self) -> str:
        return self.submission.submission_id


@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    allowed_template: str
    requirements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourceRecord:
    line_no: int
    raw: object = None
    error: SubmissionError | None = None


@dataclass
class ImportSummary:
    accepted: list[str] = field(default_factory=list)
    duplicate: list[str] = field(default_factory=list)
    errors: list[dict[str, object]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Evidence:
    submission_id: str
    field: Literal["text", "code"]
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Literal["similarity", "rubric_feedback", "processing_error"]
    score: float | None
    evidence: tuple[Evidence, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    report_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    findings: tuple[Finding, ...]
    created_at: str
    review_required: bool


class ReportPayload(RootModel[AnalysisReport]):
    def to_domain(self) -> AnalysisReport:
        return self.root


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    assignment: Assignment
    mode: Literal["baseline", "stub"] = "baseline"
    config_version: str = "1"

    def config_payload(self) -> dict[str, object]:
        return {
            "assignment": asdict(self.assignment),
            "mode": self.mode,
            "config_version": self.config_version,
        }


@dataclass(frozen=True, slots=True)
class TeacherDecision:
    report_id: str
    teacher_id: str
    outcome: DecisionOutcome
    rationale: str | None = None
    decision_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: str = field(default_factory=utc_timestamp)


class TeacherDecisionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    decision_id: str
    report_id: str
    teacher_id: str
    outcome: DecisionOutcome
    rationale: str | None
    created_at: Timestamp

    def to_domain(self) -> TeacherDecision:
        return TeacherDecision(**self.model_dump(mode="json"))

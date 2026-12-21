from datetime import datetime
from typing import ClassVar

from sqlalchemy import DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map: ClassVar = {
        str: Text,
        datetime: DateTime(timezone=True),
        dict: JSONB,
    }


class SubmissionRow(Base):
    __tablename__ = "submissions"
    submission_id: Mapped[str] = mapped_column(primary_key=True)
    student_id: Mapped[str]
    assignment_id: Mapped[str] = mapped_column(index=True)
    submission_hash: Mapped[str]
    payload: Mapped[dict]


class JobRow(Base):
    __tablename__ = "analysis_jobs"
    job_id: Mapped[str] = mapped_column(primary_key=True)
    submission_id: Mapped[str] = mapped_column(
        ForeignKey("submissions.submission_id"), index=True
    )
    submission_hash: Mapped[str]
    analyzer_id: Mapped[str]
    config_hash: Mapped[str]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str]
    attempt_no: Mapped[int]
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error_code: Mapped[str | None]


class ReportRow(Base):
    __tablename__ = "analysis_reports"
    report_id: Mapped[str] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("analysis_jobs.job_id"), unique=True)
    payload: Mapped[dict]


class AttemptRow(Base):
    __tablename__ = "job_attempts"
    job_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_jobs.job_id", ondelete="CASCADE"), primary_key=True
    )
    attempt_no: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str]
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    error_code: Mapped[str | None]


class DecisionRow(Base):
    __tablename__ = "teacher_decisions"
    decision_id: Mapped[str] = mapped_column(primary_key=True)
    report_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_reports.report_id"), index=True
    )
    teacher_id: Mapped[str]
    outcome: Mapped[str]
    rationale: Mapped[str | None]
    created_at: Mapped[datetime]

from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    field_validator,
    model_validator,
)

from school_lab.models import AIDeclaration, Submission


def is_json_object(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(key, str) for key in value)


def _utf8(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Строка должна быть представима в UTF-8") from exc
    return value


def _nonempty(value: str) -> str:
    if not value.strip():
        raise ValueError("Требуется непустая строка")
    return value


UTF8Text = Annotated[str, AfterValidator(_utf8)]
NonemptyText = Annotated[UTF8Text, AfterValidator(_nonempty)]


class DeclarationInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    used: bool
    tool: NonemptyText | None
    purpose: NonemptyText | None
    verified_by_student: bool

    @model_validator(mode="after")
    def check_used_fields(self) -> "DeclarationInput":
        if self.used and (self.tool is None or self.purpose is None):
            raise ValueError("При used=true обязательны инструмент и цель")
        return self


class SubmissionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    schema_version: int
    submission_id: NonemptyText
    student_id: NonemptyText
    assignment_id: NonemptyText
    submitted_at: UTF8Text
    text: UTF8Text
    code: UTF8Text
    template_id: NonemptyText | None
    ai_declaration: DeclarationInput

    @field_validator("schema_version", mode="before")
    @classmethod
    def supported_version(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("Ожидается целое число")
        if value != 1:
            raise ValueError("Поддерживается версия схемы 1")
        return value

    @field_validator("ai_declaration", mode="before")
    @classmethod
    def declaration_object(cls, value: object) -> object:
        if not is_json_object(value):
            raise ValueError("Ожидается JSON-объект со строковыми ключами")
        return value

    @field_validator("submitted_at")
    @classmethod
    def timestamp(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Ожидается дата и время ISO 8601") from exc
        if parsed.utcoffset() is None:
            raise ValueError("Часовой пояс обязателен")
        return value

    @model_validator(mode="after")
    def has_content(self) -> "SubmissionInput":
        if not self.text.strip() and not self.code.strip():
            raise ValueError("Текст или код должны быть непустыми")
        return self

    def to_domain(self) -> Submission:
        return Submission(
            **self.model_dump(exclude={"ai_declaration"}),
            ai_declaration=AIDeclaration(**self.ai_declaration.model_dump()),
        )

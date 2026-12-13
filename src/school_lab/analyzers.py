from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from school_lab.errors import AnalysisFailure
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import (
    AnalysisContext,
    AnalysisReport,
    Evidence,
    Finding,
    Submission,
)


class Analyzer(Protocol):
    @property
    def analyzer_id(self) -> str: ...
    @property
    def analyzer_version(self) -> str: ...

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport: ...


def validate_report(report: object, value: Submission, ctx: AnalysisContext) -> None:
    if not isinstance(report, AnalysisReport):
        raise AnalysisFailure("Ожидается AnalysisReport")
    if (
        report.submission_id != value.submission_id
        or report.submission_hash != submission_hash(value)
    ):
        raise AnalysisFailure("Отчёт ссылается на другую версию сдачи")
    if report.config_hash != stable_hash(ctx.config_payload()):
        raise AnalysisFailure("Отчёт использует другую конфигурацию")
    if not all(
        isinstance(item, str) and item.strip()
        for item in (report.report_id, report.analyzer_id, report.analyzer_version)
    ):
        raise AnalysisFailure("Идентификаторы отчёта и анализатора обязательны")
    if type(report.review_required) is not bool:
        raise AnalysisFailure("review_required должен быть bool")
    try:
        created = datetime.fromisoformat(report.created_at)
    except (ValueError, TypeError) as exc:
        raise AnalysisFailure("Время отчёта имеет неверный формат") from exc
    if created.tzinfo is None or created.utcoffset() is None:
        raise AnalysisFailure("Часовой пояс времени отчёта обязателен")
    if not isinstance(report.findings, tuple):
        raise AnalysisFailure("findings должен быть кортежем")
    line_counts = {
        "text": len(value.text.splitlines()),
        "code": len(value.code.splitlines()),
    }
    for finding in report.findings:
        if not isinstance(finding, Finding):
            raise AnalysisFailure("Ожидается Finding")
        if finding.kind not in ("similarity", "rubric_feedback", "processing_error"):
            raise AnalysisFailure("Неизвестный kind")
        score = finding.score
        if score is not None and (
            type(score) not in (int, float) or not 0 <= score <= 1
        ):
            raise AnalysisFailure("score должен быть конечным числом 0–1 либо None")
        if not isinstance(finding.explanation, str) or not finding.explanation.strip():
            raise AnalysisFailure("Объяснение наблюдения обязательно")
        if not isinstance(finding.evidence, tuple):
            raise AnalysisFailure("evidence должен быть кортежем")
        for evidence in finding.evidence:
            if not isinstance(evidence, Evidence):
                raise AnalysisFailure("Ожидается Evidence")
            if evidence.submission_id != value.submission_id or evidence.field not in (
                "text",
                "code",
            ):
                raise AnalysisFailure(
                    "Evidence ссылается на неизвестный объект или поле"
                )
            if (
                type(evidence.start_line) is not int
                or type(evidence.end_line) is not int
            ):
                raise AnalysisFailure("Номер строки должен быть int")
            if (
                not 1
                <= evidence.start_line
                <= evidence.end_line
                <= line_counts[evidence.field]
            ):
                raise AnalysisFailure("Evidence выходит за границы исходного текста")


def make_report(
    value: Submission,
    ctx: AnalysisContext,
    analyzer_id: str,
    version: str,
    findings: tuple[Finding, ...],
    *,
    review_required: bool = False,
) -> AnalysisReport:
    report = AnalysisReport(
        report_id=str(uuid4()),
        submission_id=value.submission_id,
        submission_hash=submission_hash(value),
        analyzer_id=analyzer_id,
        analyzer_version=version,
        config_hash=stable_hash(ctx.config_payload()),
        findings=findings,
        created_at=datetime.now(UTC).isoformat(),
        review_required=review_required,
    )
    validate_report(report, value, ctx)
    return report


def nonempty_line_numbers(text: str) -> tuple[int, ...]:
    return tuple(
        number for number, line in enumerate(text.splitlines(), 1) if line.strip()
    )


class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0"

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport:
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")
        text_lines = nonempty_line_numbers(submission.text)
        code_lines = nonempty_line_numbers(submission.code)
        evidence = tuple(
            Evidence(submission.submission_id, field_name, line_no, line_no)
            for field_name, numbers in (("text", text_lines), ("code", code_lines))
            for line_no in numbers
        )
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=evidence,
            explanation=(
                f"Непустые строки: text={len(text_lines)}, code={len(code_lines)}. "
                "Подсчёт отражает только объём сдачи."
            ),
        )
        return make_report(
            submission, context, self.analyzer_id, self.analyzer_version, (finding,)
        )


def template_ranges(source_code: str, template: str) -> tuple[tuple[int, int], ...]:
    if not template.strip():
        return ()
    source_lines = source_code.splitlines()
    template_lines = template.splitlines()
    width = len(template_lines)
    return tuple(
        (index + 1, index + width)
        for index in range(len(source_lines) - width + 1)
        if source_lines[index : index + width] == template_lines
    )


class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0"

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport:
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")
        ranges = template_ranges(submission.code, context.assignment.allowed_template)
        evidence = tuple(
            Evidence(submission.submission_id, "code", start, end)
            for start, end in ranges
        )
        explanation = (
            f"Найдены разрешённые совпадения с шаблоном: {len(ranges)}."
            if ranges
            else "Точных совпадений с разрешённым шаблоном: 0."
        )
        finding = Finding("similarity", None, evidence, explanation)
        return make_report(
            submission, context, self.analyzer_id, self.analyzer_version, (finding,)
        )


class DeclarationAnalyzer:
    analyzer_id = "declaration"
    analyzer_version = "1.0"

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport:
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")

        declaration = submission.ai_declaration
        if declaration.used and not all(
            isinstance(value, str) and value.strip()
            for value in (declaration.tool, declaration.purpose)
        ):
            raise AnalysisFailure("При использовании ИИ укажите инструмент и цель")
        explanation = (
            f"Использование ИИ заявлено. Инструмент: {declaration.tool}; цель: {declaration.purpose}."
            if declaration.used
            else "Использование ИИ не заявлено. Авторство текста автоматически не определялось."
        )
        finding = Finding("rubric_feedback", None, (), explanation)
        return make_report(
            submission,
            context,
            self.analyzer_id,
            self.analyzer_version,
            (finding,),
            review_required=declaration.used and not declaration.verified_by_student,
        )


class AnalyzerRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], Analyzer]] = {}

    def register(self, name: str, factory: Callable[[], Analyzer]) -> None:
        if not name.strip() or name in self._factories:
            raise AnalysisFailure("Требуется непустое уникальное имя анализатора")
        self._factories[name] = factory

    def create(self, name: str) -> Analyzer:
        try:
            factory = self._factories[name]
        except KeyError as exc:
            raise AnalysisFailure(f"Неизвестный анализатор: {name}") from exc
        analyzer = factory()
        if analyzer.analyzer_id != name:
            raise AnalysisFailure("Имя регистрации не совпадает с analyzer_id")
        return analyzer

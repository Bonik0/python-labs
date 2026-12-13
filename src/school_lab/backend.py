from pydantic import ValidationError

from school_lab.dto import SubmissionInput, is_json_object
from school_lab.errors import SubmissionError
from school_lab.models import Acceptance, ImportSummary
from school_lab.services import SubmissionService
from school_lab.sources import SubmissionSource


def accept_payload(raw: object, service: SubmissionService) -> Acceptance:
    if not is_json_object(raw):
        raise SubmissionError(
            "schema_error", "submission", "Ожидается JSON-объект со строковыми ключами"
        )
    try:
        dto = SubmissionInput.model_validate(raw)
    except ValidationError as exc:
        error = exc.errors(include_url=False, include_input=False)[0]
        reason = error.get("ctx", {}).get("error")
        field = ".".join(map(str, error["loc"])) or "text/code"
        message = str(reason) if isinstance(reason, ValueError) else error["msg"]
        raise SubmissionError("schema_error", field, message) from exc
    return service.accept(dto.to_domain())


def import_source(
    source: SubmissionSource, service: SubmissionService
) -> ImportSummary:
    summary = ImportSummary()
    with source.open() as records:
        for record in records:
            if record.error is not None:
                summary.errors.append(
                    {"line_no": record.line_no, **record.error.to_dict()}
                )
                continue
            try:
                outcome = accept_payload(record.raw, service)
            except SubmissionError as exc:
                summary.errors.append({"line_no": record.line_no, **exc.to_dict()})
            else:
                target = (
                    summary.accepted
                    if outcome.status == "accepted"
                    else summary.duplicate
                )
                target.append(outcome.submission_id)
    return summary

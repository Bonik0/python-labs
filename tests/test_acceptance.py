import json
from copy import deepcopy
from dataclasses import asdict, replace
from enum import IntEnum
from pathlib import Path

import pytest

from school_lab.backend import DeclarationInput, accept_payload, import_jsonl
from school_lab.errors import SubmissionError
from school_lab.hashing import submission_hash
from school_lab.models import AIDeclaration, Submission

DATA = Path(__file__).resolve().parents[1] / "data"


class SchemaVersion(IntEnum):
    V1 = 1


def test_accept_payload_preserves_input(payload, service):
    payload["text"] = "  Пояснение\r\n\n"
    payload["code"] = "\n    return result  \n"
    original = deepcopy(payload)

    accepted = accept_payload(payload, service)

    assert accepted.status == "accepted"
    assert isinstance(accepted.submission, Submission)
    assert isinstance(accepted.submission.ai_declaration, AIDeclaration)
    assert service.repository.get(accepted.submission_id) is accepted.submission
    assert asdict(accepted.submission) == payload == original
    assert accepted.content_hash == submission_hash(accepted.submission)


@pytest.mark.parametrize(
    ("updates", "field", "code"),
    [
        ({"submitted_at": "2026-09-01T10:01:00"}, "submitted_at", "schema_error"),
        ({"submitted_at": "ошибка"}, "submitted_at", "schema_error"),
        ({"student_id": " \t"}, "student_id", "schema_error"),
        ({"template_id": " "}, "template_id", "schema_error"),
        ({"assignment_id": 1}, "assignment_id", "schema_error"),
        ({"code": 123}, "code", "schema_error"),
        ({0: "extra"}, "submission", "schema_error"),
        ({"studnet_id": "extra"}, "studnet_id", "schema_error"),
        ({"ai_declaration": {"used": True}}, "ai_declaration.tool", "schema_error"),
        ({"ai_declaration": {0: False}}, "ai_declaration", "schema_error"),
        (
            {"ai_declaration": DeclarationInput.model_construct(
                used="yes", tool="IDE", purpose="review", verified_by_student=1
            )},
            "ai_declaration",
            "schema_error",
        ),
        (
            {"ai_declaration": {"used": True, "tool": "IDE", "purpose": None,
                                "verified_by_student": True}},
            "ai_declaration",
            "schema_error",
        ),
        (
            {"ai_declaration": {"used": 1, "tool": None, "purpose": None,
                                "verified_by_student": True}},
            "ai_declaration.used",
            "schema_error",
        ),
        (
            {"ai_declaration": {"used": "false", "tool": None, "purpose": None,
                                "verified_by_student": True}},
            "ai_declaration.used",
            "schema_error",
        ),
        ({"schema_version": True}, "schema_version", "schema_error"),
        ({"schema_version": 1.0}, "schema_version", "schema_error"),
        ({"schema_version": SchemaVersion.V1}, "schema_version", "schema_error"),
        ({"schema_version": 2}, "schema_version", "schema_error"),
        ({"text": " ", "code": "\n"}, "text/code", "schema_error"),
        ({"text": "\ud800"}, "text", "schema_error"),
    ],
)
def test_invalid_payload_leaves_repository_unchanged(payload, service, updates, field, code):
    accepted = accept_payload(payload, service)
    invalid = payload | updates
    original = deepcopy(invalid)

    with pytest.raises(SubmissionError) as caught:
        accept_payload(invalid, service)

    error = caught.value.to_dict()
    assert error == {"code": code, "field": field, "message": caught.value.message}
    assert error["message"]
    assert invalid == original
    assert len(service.repository) == 1
    assert service.repository.get(accepted.submission_id) is accepted.submission



def test_service_duplicate_and_conflict(payload, service):
    declaration = AIDeclaration(**payload["ai_declaration"])
    submission = Submission(**(payload | {"ai_declaration": declaration}))
    accepted = service.accept(submission)
    duplicate = service.accept(replace(submission))

    assert accepted.status == "accepted"
    assert duplicate.status == "duplicate"
    assert duplicate.submission is accepted.submission
    assert duplicate.content_hash == accepted.content_hash

    with pytest.raises(SubmissionError) as caught:
        service.accept(replace(submission, code=submission.code + "\n"))
    assert caught.value.code == "conflict"
    assert caught.value.field == "submission_id"
    assert len(service.repository) == 1
    stored = service.repository.get(submission.submission_id)
    assert stored is submission
    assert submission_hash(stored) == accepted.content_hash


def test_new_submission_id_preserves_both_versions(payload, service):
    first = accept_payload(payload, service)
    revised_payload = payload | {
        "submission_id": f"{first.submission_id}-v2",
        "code": payload["code"] + "\n# Новая версия\n",
    }

    second = accept_payload(revised_payload, service)

    assert first.status == second.status == "accepted"
    assert second.submission_id == revised_payload["submission_id"]
    assert second.submission.code == revised_payload["code"]
    assert second.content_hash != first.content_hash
    assert len(service.repository) == 2
    assert service.repository.get(first.submission_id) is first.submission
    assert service.repository.get(second.submission_id) is second.submission
    assert first.submission.code == payload["code"]


def test_hash_ignores_json_key_order(payload, service):
    first = accept_payload(payload, service)
    reversed_payload = dict(reversed(list(payload.items())))
    second = accept_payload(reversed_payload, service)
    assert second.status == "duplicate"
    assert second.content_hash == first.content_hash


@pytest.mark.parametrize(
    "corrupt_line",
    [b"{broken", b'{"schema_version":' + b"9" * 5000 + b"}", b"\xff"],
    ids=["invalid-syntax", "oversized-integer", "invalid-utf8"],
)
def test_import_continues_after_corrupt_line(tmp_path, payload, service, corrupt_line):
    path = tmp_path / "submissions.jsonl"
    rows = [
        json.dumps(payload).encode("utf-8"),
        corrupt_line,
        json.dumps(payload | {"submission_id": "second"}).encode("utf-8"),
    ]
    path.write_bytes(b"\n".join(rows) + b"\n")

    first, broken, last = import_jsonl(path, service)

    assert (first.line_no, broken.line_no, last.line_no) == (1, 2, 3)
    assert first.outcome.status == last.outcome.status == "accepted"
    assert broken.outcome.code == "invalid_json"
    assert len(service.repository) == 2


def test_import_distinguishes_errors_and_duplicate(service):
    results = list(import_jsonl(DATA / "invalid_submissions.jsonl", service))
    assert [row.line_no for row in results] == [1, 2, 3, 4, 5, 6]
    assert [results[i].outcome.status for i in (0, 2, 5)] == [
        "accepted", "duplicate", "accepted",
    ]
    assert [results[i].outcome.code for i in (1, 3, 4)] == [
        "invalid_json", "conflict", "schema_error",
    ]
    assert len(service.repository) == 2


def test_public_corpus_is_accepted_then_deduplicated(service):
    path = DATA / "submissions.jsonl"
    accepted = list(import_jsonl(path, service))
    repeated = list(import_jsonl(path, service))
    assert [row.outcome.status for row in accepted] == ["accepted"] * 12
    assert [row.outcome.status for row in repeated] == ["duplicate"] * 12
    assert [row.outcome.content_hash for row in accepted] == [
        row.outcome.content_hash for row in repeated
    ]
    assert len(service.repository) == 12

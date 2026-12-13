import json

from school_lab.errors import SubmissionError


def _reject_repeated_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SubmissionError("invalid_json", key, "Повтор ключа в JSON-объекте")
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    raise SubmissionError("invalid_json", "json", f"Недопустимое значение {value}")


def decode_json(line: str) -> object:
    try:
        return json.loads(
            line,
            object_pairs_hook=_reject_repeated_keys,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise SubmissionError(
            "invalid_json", "json", f"Ошибка JSON около столбца {exc.colno}"
        ) from exc
    except ValueError as exc:
        raise SubmissionError(
            "invalid_json", "json", "Число превышает предел декодера JSON"
        ) from exc
    except RecursionError as exc:
        raise SubmissionError(
            "invalid_json", "json", "Превышена допустимая вложенность JSON"
        ) from exc

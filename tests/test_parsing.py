import json

import pytest

from school_lab.errors import SubmissionError
from school_lab.parsing import decode_json


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("{broken", "json"),
        ('{"nested":{"used":false,"used":true}}', "used"),
        ('{"score":NaN}', "json"),
        ('{"score":Infinity}', "json"),
        ("", "json"),
    ],
)
def test_invalid_json(line, field):
    with pytest.raises(SubmissionError) as caught:
        decode_json(line)
    assert caught.value.code == "invalid_json"
    assert caught.value.field == field
    assert caught.value.message


def test_decode_preserves_content(payload):
    payload["text"] = "  первая строка\r\n\nвторая строка  "
    assert decode_json(json.dumps(payload)) == payload

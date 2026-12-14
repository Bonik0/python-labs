import ast
import io
import tokenize

from school_lab.similarity.models import LocatedToken, Occurrence, Ranges

SKIP = {
    tokenize.COMMENT,
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.ENDMARKER,
    tokenize.ENCODING,
}


def source_tokens(source: str) -> list[LocatedToken]:
    ast.parse(source)
    tokens = []
    for token in tokenize.generate_tokens(io.StringIO(source, newline=None).readline):
        if token.type in SKIP:
            continue
        if token.type == tokenize.ERRORTOKEN:
            raise tokenize.TokenError("Недопустимый токен", token.start)
        tokens.append(
            LocatedToken(
                (tokenize.tok_name[token.type], token.string),
                token.start[0],
                token.end[0],
            )
        )
    return tokens


def ngram_occurrences(tokens: list[LocatedToken], n: int = 3) -> list[Occurrence]:
    if n < 1:
        raise ValueError("Размер окна должен быть положительным")
    return [
        Occurrence(
            tuple(token.value for token in tokens[i : i + n]),
            tokens[i].start_line,
            tokens[i + n - 1].end_line,
        )
        for i in range(len(tokens) - n + 1)
    ]


def overlaps(start: int, end: int, ranges: Ranges) -> bool:
    return any(
        start <= template_end and end >= template_start
        for template_start, template_end in ranges
    )

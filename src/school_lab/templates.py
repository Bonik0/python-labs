from io import StringIO


def _physical_lines(text: str) -> list[str]:
    return [line.removesuffix("\n") for line in StringIO(text, newline=None)]


def template_ranges(source_code: str, template: str) -> tuple[tuple[int, int], ...]:
    if not template.strip():
        return ()
    source_lines = _physical_lines(source_code)
    template_lines = _physical_lines(template)
    width = len(template_lines)
    return tuple(
        (index + 1, index + width)
        for index in range(len(source_lines) - width + 1)
        if source_lines[index : index + width] == template_lines
    )

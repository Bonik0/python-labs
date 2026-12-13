# ЛР 1 Приём и анализ работ (Backend)

Пакет `school_lab` проверяет сдачи через Pydantic, хранит их в памяти и анализирует код без выполнения.

## Установка и запуск

Нужен Python 3.11 или новее. Команды для Bash выполняются из корня проекта.

```bash
python3 -m venv .venv-check
source .venv-check/bin/activate
python -m pip install '.[backend,dev]'
python -m pytest
python main.py
python main.py data/invalid_submissions.jsonl
```

По умолчанию CLI читает `data/submissions.jsonl`. Второй запуск показывает обработку дубликата, конфликта и ошибок входных данных.

CLI выводит два JSON-документа.

1. Сводка `ImportSummary` содержит идентификаторы принятых сдач (`accepted`) и дубликатов (`duplicate`), а также список ошибок `errors` с полями `line_no`, `code`, `field`, `message`. После ошибки импорт продолжается.
2. Массив отчётов по принятым сдачам. Анализатор `length` считает непустые строки текста и кода. Анализатор `template` ищет в коде весь шаблон из `data/assignments.json` с точностью до строки и пробела.

## Повторный импорт и подключение анализатора

```python
from school_lab.analyzers import DeclarationAnalyzer
from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.models import AnalysisContext, Assignment
from school_lab.sources import InMemorySource, JSONLSource

app = build_application()
source = JSONLSource("data/submissions.jsonl")
first = import_source(source, app.submission_service)

with source.open() as records:
    in_memory = InMemorySource([record.raw for record in records])
second = import_source(in_memory, app.submission_service)
assert second.duplicate == first.accepted

app.analysis_service.registry.register("declaration", DeclarationAnalyzer)
assignment = Assignment(
    "assignment-01", "from typing import Iterable\n", ("Наличие функции solve",)
)
context = AnalysisContext(assignment)
report = app.analysis_service.run(first.accepted[0], "declaration", context)
print(report.review_required)
```

[Результаты проверок и ограничения](reports/lab-1.md)

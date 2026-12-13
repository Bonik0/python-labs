# ЛР 1 Приём и анализ работ (Backend)

Пакет `school_lab` проверяет сдачи через Pydantic, хранит их в памяти и анализирует код без выполнения.

## Установка и запуск

Нужен Python 3.11 или новее. Команды для Bash выполняются из корня проекта.

```bash
python3 -m venv .venv-check
source .venv-check/bin/activate
python -m pip install '.[backend,dev]'
python -m pytest
python -m ruff check main.py src tests
python -m ruff format --check main.py src tests
python main.py
python main.py data/invalid_submissions.jsonl
```

По умолчанию CLI читает `data/submissions.jsonl`. Второй запуск демонстрирует дубликат, конфликт и ошибки входных данных. Для него ожидается код завершения `1`.

| Код завершения | Значение |
| --- | --- |
| 0 | Импорт завершён без ошибок, все принятые сдачи проанализированы. Дубликаты допустимы. |
| 1 | При импорте возникли ошибки отдельных строк или CLI пропустил анализ из-за неизвестного задания. |
| 2 | Ошибка аргументов, чтения источника или справочника заданий. Диагностика выводится в stderr. |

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

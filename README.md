ЛР1 проверяет и анализирует сдачи из JSONL. ЛР2 ищет похожие решения одного задания. Обе программы обрабатывают код без выполнения.

## Установка

Нужен Python 3.11 или новее. Выполняйте команды в Bash из корня проекта.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[backend,dev]'
```

## Запуск

```bash
# ЛР1 — приём и анализ работ
python cli/lab1.py

# ЛР2 — пять наиболее похожих работ
python cli/lab2.py --assignment-id assignment-01 --submission-id sub-001 --top-k 5

# ЛР2 — все допустимые пары задания
python cli/lab2.py --assignment-id assignment-01
```

По умолчанию ЛР1 читает `data/submissions.jsonl`, ЛР2 — `data/lab2/submissions.jsonl`. Чтобы использовать свой JSONL, укажите путь после имени скрипта. 

## Проверки

```bash
python -m pytest -q
python -m ruff check cli scripts src tests
python -m ruff format --check cli scripts src tests
python scripts/benchmark.py
```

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

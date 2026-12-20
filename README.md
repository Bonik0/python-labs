# Лабораторные работы по Python

ЛР1 принимает и анализирует сдачи из JSONL. ЛР2 ищет похожие решения одного задания. ЛР3 запускает анализ через FastAPI и хранит историю в PostgreSQL. ЛР4 добавляет повторы и восстановление заданий.

## Установка

Нужен Python 3.11 или новее. Выполняйте команды из корня проекта.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[backend]'
```

## ЛР1 и ЛР2 · Командная строка

```bash
python cli/lab1.py
python cli/lab2.py --assignment-id assignment-01
python cli/lab2.py --assignment-id assignment-01 --search index --submission-id sub-001 --top-k 5
```

По умолчанию ЛР1 читает `data/submissions.jsonl`, ЛР2 — `data/lab2/submissions.jsonl`. Путь к своему JSONL укажите после имени скрипта.


## ЛР1 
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


## ЛР3 и ЛР4 · Backend

Нужен Docker Compose. Перед первым запуском скопируйте [`.env.example`](.env.example) в `.env`. Задайте `POSTGRES_PASSWORD` и замените оба токена в `AUTH_TOKENS`. Для каждого значения отдельно выполните `openssl rand -hex 24`.

```bash
docker compose up -d --wait
python -m alembic upgrade head
python -m uvicorn school_lab.api.app:create_app --factory --workers 1
```

Дождитесь ответа 200 от `GET /health/ready` перед отправкой сдачи. В [Swagger UI](http://127.0.0.1:8000/docs) нажмите **Authorize** и введите токен студента.

1. В `POST /submissions` отправьте первую строку [`data/submissions.jsonl`](data/submissions.jsonl).
2. В `POST /submissions/sub-001/analysis` передайте `{"analyzer_id":"length","idempotency_key":"run-1"}`. Сохраните `job_id` из ответа.
3. Проверьте статус через `GET /jobs/{job_id}`. Для отмены используйте `POST /jobs/{job_id}/cancel`.
4. После `succeeded` получите отчёты через `GET /submissions/sub-001/reports`.

Повтор запроса на анализ с теми же параметрами и ключом вернёт прежний `job_id`. При перезапуске сервис восстанавливает очередь и повторяет прерванный анализ в пределах трёх попыток. Используйте один экземпляр API с `--workers 1`. При обновлении с ЛР3 выполните `python -m alembic upgrade head` перед запуском.

```bash
curl -i http://127.0.0.1:8000/health/live
curl -i http://127.0.0.1:8000/health/ready
```

## Проверки

Для тестов PostgreSQL и HTTP раскомментируйте `TEST_DATABASE_URL` в `.env` и один раз подготовьте отдельную БД при запущенном PostgreSQL. Без этой переменной pytest пропустит интеграционные тесты ЛР3 и ЛР4.

```bash
docker compose exec postgres createdb -U school school_test
source .env
DATABASE_URL="${TEST_DATABASE_URL:?}" python -m alembic upgrade head
```

```bash
python -m pytest -q
python -m scripts.benchmark_jobs
python -m ruff check cli scripts src tests
python -m ruff format --check cli scripts src tests
```

## Отчёты

- [ЛР1 — приём работ и расширяемые анализаторы](reports/lab-1.md)
- [ЛР2 — анализ сходства, оценка и замеры](reports/lab-2.md)
- [ЛР3 — конкурентная обработка и состояние системы](reports/lab-3.md)
- [ЛР4 — отказы и восстановление](reports/lab-4.md)

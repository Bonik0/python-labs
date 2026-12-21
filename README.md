# Лабораторные работы по Python

- **CLI** проверяет сдачи из JSONL, считает непустые строки, находит совпадения с шаблоном и сравнивает работы.
- **HTTP-сервис** принимает сдачи с AI-декларацией, выполняет анализ в фоне и хранит отчёты и решения преподавателей в PostgreSQL.

## Установка зависимостей для CLI и тестов

Выполняйте команды из корня проекта в Bash. Для CLI и тестов нужен Python 3.11 или новее. Для запуска сервиса достаточно Docker с Compose v2.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[backend]'
```

## CLI-приложения

```bash
# ЛР1. Импорт и анализ сдач
python cli/lab1.py

# ЛР2. Сравнение всех пар работ разных студентов по одному заданию
python cli/lab2.py --assignment-id assignment-01

# ЛР2. Поиск пяти наиболее похожих работ по индексу
python cli/lab2.py --assignment-id assignment-01 --submission-id sub-001 --search index --top-k 5
```

По умолчанию ЛР1 читает [data/submissions.jsonl](data/submissions.jsonl), ЛР2 читает [data/lab2/submissions.jsonl](data/lab2/submissions.jsonl). Путь к своему JSONL укажите сразу после имени скрипта.

## Установка сервиса

Нужны запущенный Docker с Compose v2, OpenSSL, curl и свободные порты `8000` и `55432`.

При первом запуске из корня проекта создайте `.env` и сгенерируйте три случайных значения.

```bash
cp .env.example .env
openssl rand -hex 24
openssl rand -hex 24
openssl rand -hex 24
```

В `.env` задайте первое значение в `POSTGRES_PASSWORD`, вторым и третьим замените `<student-token>` и `<teacher-token>` в `AUTH_TOKENS`.

```bash
docker compose up --build -d --wait
curl -fsS http://127.0.0.1:8000/health/ready
```

Миграции применяются автоматически. Ответ `{"status":"ready"}` означает, что сервис готов.

## Пример использования сервиса

Откройте [Swagger UI](http://127.0.0.1:8000/docs). В **Authorize** введите токен из `.env` без префикса `Bearer`. Для смены роли нажмите **Logout** и войдите с другим токеном.

1. **Студент.** Отправьте первую строку [синтетических сдач](data/submissions.jsonl) целиком в `POST /submissions`.
2. Укажите `id=sub-001` в `POST /submissions/{id}/analysis` с телом `{"analyzer_id":"template","idempotency_key":"run-1"}`. Подставьте полученный `job_id` в поле `id` запроса `GET /jobs/{id}` и дождитесь статуса `succeeded`.
3. **Преподаватель.** Выполните `GET /submissions/{id}/reports` с `id=sub-001`. Проверьте `explanation` и `evidence` в массиве `findings`. Скопируйте `report_id` из отчёта.
4. Отправьте в `POST /reports/{report_id}/decisions` решение `{"outcome":"no_issue","rationale":"Совпадение с разрешённым шаблоном"}`.
5. **Студент.** Откройте свой отчёт в `GET /submissions/{id}/reports` с `id=sub-001` и решение преподавателя в `GET /reports/{report_id}/decisions`.

## Проверки

Для интеграционных тестов раскомментируйте `TEST_DATABASE_URL` в `.env`. При запущенном сервисе один раз создайте отдельную тестовую базу и примените миграции.

```bash
docker compose exec postgres createdb -U school school_test
source .env
DATABASE_URL="${TEST_DATABASE_URL:?}" python -m alembic upgrade head
```

Без `TEST_DATABASE_URL` pytest пропустит тесты PostgreSQL и HTTP.

```bash
python -m pytest -q
python -m ruff check cli scripts src tests
python -m ruff format --check cli scripts src tests
```

## Остановка и повторный запуск

Остановите сервис командой `docker compose down`. Данные сохраняются в томе PostgreSQL. Для повторного запуска используйте `docker compose up -d --wait` с прежним `.env`.

## Отчёты

- [ЛР1 — приём работ и расширяемые анализаторы](reports/lab-1.md)
- [ЛР2 — анализ сходства, оценка и замеры](reports/lab-2.md)
- [ЛР3 — конкурентная обработка и состояние системы](reports/lab-3.md)
- [ЛР4 — надёжность, ручной разбор и релиз](reports/lab-4.md)

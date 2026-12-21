FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml .
COPY src src
RUN python -m pip install --no-cache-dir '.[backend]'
COPY alembic.ini .
COPY alembic alembic
COPY data/assignments.json data/
CMD ["sh", "-c", "python -m alembic upgrade head && exec python -m uvicorn school_lab.api.app:create_app --factory --host 0.0.0.0 --workers 1"]

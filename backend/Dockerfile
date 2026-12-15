FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
RUN pip install .

COPY alembic.ini ./
COPY migrations ./migrations

# On Cloud Run, EE_DATABASE_URL points at Turso and PORT is set for us. Locally (docker compose)
# this SQLite file and port 8000 are used.
ENV EE_DATABASE_URL=sqlite:////data/employexpress.db
EXPOSE 8000

# Apply database migrations (a no-op when up to date), then start the API.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

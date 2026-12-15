FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml README.md constraints.txt ./
COPY src/ src/
RUN python -m pip install --no-cache-dir -c constraints.txt ".[test]" && python -m pip check

COPY alembic.ini ./
COPY migrations/ migrations/
COPY data/ data/
COPY scripts/ scripts/
COPY tests/ tests/
COPY experiments/ experiments/
COPY reports/quality.json reports/pairs.jsonl reports/

USER 10001:10001
EXPOSE 8000
CMD ["sh", "-ec", "alembic upgrade head && exec uvicorn python_labs.backend.api:create_app --factory --workers 1 --host 0.0.0.0 --port 8000 --no-access-log"]

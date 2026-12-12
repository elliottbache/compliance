# API image
FROM python:3.12.16-slim AS api

WORKDIR /workspace

RUN apt-get update && \
    apt-get install -y --no-install-recommends libmagic1 && \
    rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir \
    pip==26.3.1 \
    certifi==2026.10.23

COPY --from=repo_root pyproject.toml README.md LICENSE ./
COPY --from=backend src ./backend/src/
COPY --from=backend migrations ./backend/migrations/
COPY --from=backend alembic.ini ./backend/alembic.ini

RUN python -m pip install --no-cache-dir .

ENV PYTHONPATH=/workspace/backend/src

CMD ["uvicorn", "compliance.api.main:app", \
     "--host", "0.0.0.0", "--port", "8000"]


# Locust image
FROM locustio/locust:2.47.0 AS locust

RUN python -m pip install --no-cache-dir \
    SQLAlchemy==2.0.46 \
    psycopg2-binary==2.9.11

WORKDIR /workspace/scalability/load_testing

ENV PYTHONPATH=/workspace
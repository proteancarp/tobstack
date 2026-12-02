# Backend image, used for the release job and the API. Build context: repository root.
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/app ./app
COPY db/bootstrap /db/bootstrap
RUN chmod +x /db/bootstrap/apply.sh \
 && useradd --system --no-create-home appuser
USER appuser
EXPOSE 8000
# Exactly one worker: the rate limiter and reveal cache are in-process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

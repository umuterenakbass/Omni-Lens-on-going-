FROM python:3.11-slim AS base

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements-nlp.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-nlp.txt

COPY backend ./backend
COPY .env.example ./

ENV PYTHONUNBUFFERED=1
ENV APP_ENV=container

EXPOSE 8020
CMD ["python", "-m", "uvicorn", "backend.services.nlp.main:app", "--host", "0.0.0.0", "--port", "8020"]
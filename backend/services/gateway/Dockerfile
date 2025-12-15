FROM python:3.11-slim AS base

WORKDIR /app

# System deps for scientific/vision libs (minimal for gateway)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements-db.txt backend/requirements-vision.txt backend/requirements-audio.txt backend/requirements-prediction.txt backend/requirements-full.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-db.txt

COPY backend ./backend
COPY .env.example ./

ENV PYTHONUNBUFFERED=1
ENV APP_ENV=container

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.services.gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
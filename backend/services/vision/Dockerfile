FROM python:3.11-slim AS base

WORKDIR /app

# System deps for vision/model pipelines
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libglib2.0-0 \
    libsm6 \
    libxrender1 \
    libxext6 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements-db.txt backend/requirements-vision.txt backend/requirements-full.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-vision.txt

COPY backend ./backend
COPY .env.example ./

ENV PYTHONUNBUFFERED=1
ENV APP_ENV=container

EXPOSE 8010
CMD ["python", "-m", "uvicorn", "backend.services.vision.main:app", "--host", "0.0.0.0", "--port", "8010"]
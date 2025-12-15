# OmniLens Next Steps (Phase Expansion)

This guide lists concrete, incremental steps after the initial Gateway + Vision + Infra baseline.

## 1. NLP Service (Current Focus)
Goal: Provide text summarization, zero-shot event/severity classification, and (soon) sentence embeddings.
Endpoints:
- POST /summarize { text } -> summary
- POST /classify-text { text, candidate_labels? } -> labels + scores
- (Later) POST /embed { text } -> vector

Checklist:
1. Implement FastAPI service (`backend/services/nlp`).
2. Use environment models: `TEXT_SUMMARY_MODEL`, `ZERO_SHOT_TEXT_MODEL`, `SENTENCE_EMBED_MODEL`.
3. Lazy-load pipelines; return graceful error JSON if model init fails.
4. Add Dockerfile + `requirements-nlp.txt` then extend docker-compose.
5. Basic integration test via curl.

## 2. Audio Service (ASR + Event Classification)
Goal: Accept short audio clips (URL or file upload), run ASR + sound event classification (sirens/explosion).
Steps:
1. Service skeleton `backend/services/audio`.
2. Endpoints: /asr, /classify-audio.
3. Dependencies: `librosa`, `soundfile`, HF model names from env.
4. Consider storing raw audio in object storage later (skip initially).

## 3. Prediction Service (Risk Forecast)
Goal: Provide near-term risk forecast for a region/time horizon.
Steps:
1. Define forecast schema tables (migrations).
2. Service `backend/services/prediction` with `/forecast?region=...&horizon=60`.
3. Baseline method: Prophet or Statsmodels SARIMAX using historical incidents + weather.
4. Implement a stub returning random plausible values until data ingestion in place.

## 4. Fusion Engine
Goal: Combine modality signals into unified IncidentScore.
Steps:
1. Service `backend/services/fusion` with `/score` endpoint.
2. Input: vision labels, NLP severity classification, audio events, forecast baseline.
3. Weighted combination -> calibrated 0..100 score.
4. Add simple normalization runners; later refine with learned weights.

## 5. Ingestion Layer
Goal: Populate DB + streaming topics.
Sources:
- Weather (OpenWeather): periodic fetch -> `weather.raw` topic, store normalized signals.
- News (NewsAPI / GDELT): headlines -> classify -> potential incident candidates.
- USGS Earthquakes: feed polling -> immediate incident insertion.
- Camera frames: future real RTSP consumer (now simulate with sample images) -> vision classify -> topic.

Implementation Order:
1. Create `ingestion` package with job functions.
2. Use a lightweight scheduler (APScheduler or custom asyncio loop) first; later Celery.
3. Publish to Redpanda (Kafka API) topics, consume within services or a dedicated fusion worker.

## 6. Database Migrations
Goal: Formal schema evolution.
Steps:
1. Add Alembic config in `backend/migrations`.
2. First migration: incidents, incident_signals, sensor_readings (hypertable later), forecasts.
3. CLI script `scripts/db_upgrade.py` to run migrations.

## 7. Frontend Scaffold (Next.js + Tailwind)
Goal: Operator console with map + incident list.
Steps:
1. Initialize Next.js project in `frontend` (map placeholder).
2. Pages: / (dashboard), /incidents/[id].
3. Integrate WebSocket/SSE to show new incidents live.
4. Add environment variables for API base URL.

## 8. Observability & Quality
Goal: Ensure maintainability.
Steps:
1. Add structured logging (loguru or stdlib logging config) across services.
2. Basic test suite with pytest for each microservice.
3. Docker healthchecks (curl /health) for gateway, vision, nlp.
4. GitHub Actions workflow: lint + test.

## 9. Security Hardening (Later Phase)
1. JWT auth for gateway endpoints.
2. RBAC: operator vs viewer roles.
3. Rate limiting (Redis counters) for public endpoints.
4. Secrets management (avoid real keys in .env locally).

## 10. Performance & Scaling
1. Batch image/frame classification (mini-batching).
2. Caching model outputs in Redis.
3. Add embeddings store (FAISS) for incident similarity clustering.
4. Model quantization/conversion for memory reduction.

## Suggested Next Microservice Build Sequence
1. NLP Service (now)
2. Prediction stub
3. Fusion prototype
4. Ingestion jobs (weather + news)
5. Audio Service
6. Frontend scaffold

## Acceptance Criteria for Each New Service
- Health endpoint returns status + version.
- At least one functional inference endpoint with real HF output or a graceful error.
- Basic unit test (FastAPI TestClient) covering happy path + error path.
- Dockerfile builds and service starts under compose.

---
Follow this guide to expand features step-by-step; avoid starting all modalities simultaneously.
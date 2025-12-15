# OmniLens — Multimodal Incident Intelligence & Prediction Platform

## 1. Vision
OmniLens continuously ingests heterogeneous real‑world data (video streams, news, weather, sensors, geophysical feeds) to detect, interpret, score, and forecast incidents (accidents, fires, floods, earthquakes, infrastructure failures, public safety events). It fuses multimodal AI outputs into actionable intelligence: real‑time alerts, severity ranking, causal context, and short‑term risk prediction.

Think: mini Palantir / Google Crisis Response — open-source, portfolio‑grade.

## 2. Core Value
Governments, smart cities, logistics, insurance, and crisis responders suffer from:
- Delayed incident awareness
- Siloed feeds (cameras, news, IoT, weather, seismic)
- No consistent severity scoring or prioritization
- Lack of short‑term predictive risk modeling

OmniLens solves this with unified ingestion + multimodal inference + fusion scoring + time-series forecasting.

## 3. High-Level Architecture
```
                +---------------------+              +--------------------+
Video Streams -> | Vision Service     |--+        +->| Fusion Engine      |--> Incident Score + Alerts
News / Social -> | NLP Service        |  |        |  +--------------------+
Audio Feeds  ->  | Audio Service      |  +------> |  +--------------------+
Sensors/Weather->| Prediction Service |           +->| Gateway API (FastAPI) -> Frontend (Next.js)
                  +-------------------+                |
                         | Kafka / Redis / DB           v
                         +-----------------> PostgreSQL / TimescaleDB
```
Components:
- Ingestion Connectors (Kafka producers / scheduled fetchers)
- Microservices (FastAPI): vision, nlp, audio, prediction
- Fusion Engine: aggregates multimodal outputs into unified IncidentScore
- Data Stores: PostgreSQL (incidents), TimescaleDB (sensor + historical), Redis (caching), Kafka (stream bus)
- Frontend: Next.js + Tailwind, Map + Timeline + Heatmaps
- Background Jobs: Celery (batch, periodic, enrichment)

## 4. Hugging Face Tasks Utilized
Vision: object detection, image/video classification, segmentation, zero‑shot image classification.
NLP: summarization, zero-shot text classification, QA (doc + table), text ranking, similarity clustering.
Audio: ASR (speech-to-text), audio event classification (sirens, crashes, explosions).
Time Series: forecasting risk (accident likelihood, severity) using exogenous signals (weather, sensor load, historical incident density).

## 5. Technology Stack
Backend: Python (FastAPI, Pydantic, Celery), Kafka, PostgreSQL/Timescale, Redis.
AI: Hugging Face transformers + task-specific pipelines; optional local GGUF models.
Frontend: Next.js 15 + React + TailwindCSS + Mapbox/Leaflet + WebSockets.
DevOps: Docker Compose (local), GitHub Actions (CI), optional K8s (prod / scale). 

## 6. Phase Roadmap (Step-by-Step Build)
| Phase | Goal | Key Deliverables |
|-------|------|------------------|
| 0 | Foundations | Repo structure, README, env skeleton, docker baseline |
| 1 | Minimal Ingestion | Weather + News polling, mock video feed, DB schemas |
| 2 | Core Vision | Frame sampling + zero-shot image classification + object detection stub |
| 3 | Core NLP | News summarization + zero-shot severity classification + similarity clustering |
| 4 | Audio Layer | ASR pipeline + siren/explosion classification |
| 5 | Prediction | Time-series schema + baseline accident risk forecasting (Prophet or neural) |
| 6 | Fusion Engine | Scoring algorithm combining multimodal signals + calibration |
| 7 | Frontend MVP | Map + incident list + detail drawer + websocket live updates |
| 8 | Enrichment | Auto incident reports, document QA, table QA, clustering, dedup ranking |
| 9 | Optimization | Caching, batching, model quantization, load tests |
| 10 | Production Hardening | Auth, RBAC, monitoring, alert routing, scaling |

### Phase 0 (Current Focus) Detailed Steps
1. Initialize Python backend monorepo (shared deps).
2. Add FastAPI gateway with health + version endpoints.
3. Vision microservice stub exposing `/classify-image` using zero-shot image classification.
4. Docker Compose with Postgres, Redis, Kafka, gateway, vision service.
5. Define incident + sensor + forecast table schemas.
6. Add `.env.example` + config loader.
7. Provide Makefile or task scripts.

### Phase 1 Preview
- Ingestion jobs for: OpenWeather (current + alerts), NewsAPI (breaking headlines), USGS (earthquake feed), mock traffic camera frame sampler.
- Store raw payloads + normalized event entries.
- Basic severity heuristic (rule-based prototype).

## 7. Data Modeling
Tables (initial):
- incidents (id, source, type, severity, location (geom), status, raw_ref, created_at)
- incident_signals (incident_id, modality, key, value, confidence)
- sensor_readings (sensor_id, ts, metric, value)
- forecasts (region_id, ts, horizon_minutes, risk_score, model_version)
- regions (id, name, geom, metadata)

Timescale hypertables: `sensor_readings`, `forecasts`.

## 8. Fusion Scoring (Initial Heuristic)
Score components:
- Vision: object/hazard detection probabilities
- NLP: classified severity category + summary salience
- Audio: siren/explosion presence + ASR keyword matches
- Prediction: forecasted baseline risk for region/time
Weighted combination with per-modality normalization → sigmoid calibrated IncidentScore (0..100).

## 9. ML/Inference Strategy
- Start with HF pipelines (zero-shot image/text, summarization) via hosted inference endpoints (fast iteration).
- Migrate heavy models locally only when needed (add caching + batching).
- Add model registry (simple JSON) referencing versions and endpoints.

## 10. Local Development Flow
1. Copy `.env.example` → `.env` and fill secrets.
2. `docker compose up -d` (DB, Redis, Kafka, services).
3. Run gateway locally for dev: `uvicorn backend.services.gateway.main:app --reload`.
4. Send test request: `curl http://localhost:8000/health`.
5. Post image URL to vision service classification endpoint.

## 11. Frontend MVP Features (Upcoming)
- Map: live incident markers (WebSocket or SSE from gateway).
- Drawer: snapshot, severity, summary, predicted risk.
- Timeline: cluster related reports (sentence similarity).
- Heatmap: aggregated forecast risk by region.

## 12. Security & Compliance (Later Phase)
- API keys management (.env + secret manager for production)
- Auth (JWT/OAuth) for operator console
- Audit logging (incident modifications)
- Rate limiting + model endpoint resilience

## 13. Next Steps (Actionable)
- [x] Scaffold directories
- [ ] Add backend `pyproject.toml` + dependencies
- [ ] Implement gateway + vision stubs
- [ ] Compose services
- [ ] Add ingestion skeleton jobs (weather, news)

## 14. Licensing & Attribution
- Open-source (Apache 2.0 suggested)
- Hugging Face model licenses respected per model card

## 15. Contributing
Future: add guidelines (code style, branching, PR review, test coverage targets).

---
Initial scaffold complete. Proceed to Phase 0 implementation.

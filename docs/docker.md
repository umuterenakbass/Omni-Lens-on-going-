# Docker & Docker Compose Step-by-Step (macOS)

This guide walks you slowly through installing Docker, understanding what the included files do, and running the OmniLens services locally without rushing ahead.

---
## 1. What Is Docker (Plain Explanation)
Docker lets you package code + dependencies + OS libraries into portable "containers". Docker Compose orchestrates multiple containers (database, cache, your services) so they stardt together.

For OmniLens, containers allow you to:
- Avoid installing Postgres, Redis, Kafka directly on your Mac.
- Reproduce the same environment elsewhere.
- Run microservices (`gateway`, `vision`) in isolation.

---
## 2. Install Docker Desktop (macOS)
1. Go to https://www.docker.com/products/docker-desktop/
2. Download the Apple Silicon (ARM) or Intel version that matches your Mac.
3. Open the `.dmg` and drag Docker.app into Applications.
4. Launch Docker.app — first start may ask for permissions.
5. Wait until the whale icon in the menu bar shows "Docker is running".

### Verify Installation
```zsh
docker --version
docker compose version
```
You should see versions (e.g. `Docker version 27.x`, `Docker Compose version v2.x`).

---
## 3. Resource Settings (Optional but Recommended)
Open Docker Desktop Preferences > Resources:
- CPUs: 4 (or leave default)
- Memory: 4–8 GB (vision model + Kafka can use RAM)
- Swap: default is fine
Click Apply & Restart if you change anything.

---
## 4. Project Docker Files Overview
- `docker-compose.yml` — defines all services you can spin up together.
- `backend/services/gateway/Dockerfile` — how to build the gateway container.
- `backend/services/vision/Dockerfile` — how to build the vision container with model libs.
- `.dockerignore` — files excluded from images (speeds build, keeps secrets out).

### Services In Compose
| Service  | Purpose                                    | Port on Host |
|----------|---------------------------------------------|--------------|
| postgres | TimescaleDB/PostgreSQL (incident & time series) | 5432         |
| redis    | Cache, pub/sub                              | 6379         |
| zookeeper| Coordination for Kafka                      | 2181         |
| kafka    | Message bus (ingestion streams)             | 9092         |
| gateway  | FastAPI public API                          | 8000         |
| vision   | Image zero-shot classification API          | 8010         |

---
## 5. Prepare Environment File
From repo root:
```zsh
cp .env.example .env
```
You can leave defaults for now. Later you add real API keys.

---
## 6. Build Images (First Time)
From repo root (`Omni-Lens` directory):
```zsh
docker compose build
```
This reads each Dockerfile, installs dependencies, and creates local images.

### Common Build Issues
- Slow download: first build pulls base images; subsequent builds are faster.
- Network hiccup: just run `docker compose build` again.

---
## 7. Start the Stack
```zsh
docker compose up -d
```
`-d` = detached (runs in background).

### See Status
```zsh
docker compose ps
```
You should see all services with `running` state.

### View Logs
```zsh
docker compose logs -f gateway
```
Press Ctrl+C to stop tailing logs (containers keep running).

---
## 8. Test Running Containers
Health endpoints:
```zsh
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8010/health
```
Expect JSON like `{"status":"ok","version":"0.1.0"}`.

If a service fails:
```zsh
docker compose logs vision | head -50
```
Read error messages (missing dependency, network error, etc.).

---
## 9. Develop With Live Code Changes
Currently the Compose file mounts the project directory into containers (`.:/app`). If you change Python code locally, the running container does NOT auto-reload by default. Two options:

### Option A: Manual Restart
```zsh
docker compose restart gateway
```
### Option B: Enable Uvicorn Reload
Edit the CMD in the Dockerfile or override:
```zsh
docker compose run --service-ports gateway \
  python -m uvicorn backend.services.gateway.main:app --host 0.0.0.0 --port 8000 --reload
```
(Stop the original `gateway` container first with `docker compose stop gateway`.)

---
## 10. Stopping & Cleaning Up
Stop containers (keep data volumes):
```zsh
docker compose down
```
Remove volumes (erases Postgres data):
```zsh
docker compose down -v
```
Remove images if needed:
```zsh
docker image ls | grep omnilens
# choose IMAGE IDs to remove:
docker rmi <image-id>
```

---
## 11. Executing Commands Inside a Container
Example: open a shell in gateway to inspect environment:
```zsh
docker compose exec gateway /bin/bash
# or
docker compose exec gateway python -c 'import sys; print(sys.version)'
```
Exit with `exit`.

---
## 12. Troubleshooting Quick Reference
| Symptom | Cause | Fix |
|---------|-------|-----|
| `connection refused` on port | Container crashed | `docker compose logs <service>` then fix issue & restart |
| `no space left on device` | Docker disk usage high | Docker Desktop > Clean / prune images |
| Kafka can't connect | Kafka not healthy yet | Wait, or restart dependent service after Kafka shows running |
| Model download slow | HF hub rate/network | Retry; optionally set `HF_API_TOKEN` in `.env` |
| Container rebuild slow | Reinstalling deps | Use layered Dockerfile or avoid touching dependency lines |

Prune unused resources (be careful):
```zsh
docker system prune -f
```

---
## 13. Next After Mastering Basics
Once you are comfortable:
1. Add Alembic migrations for database schema.
2. Add NLP service container.
3. Implement ingestion jobs (weather/news) as separate worker service (Celery or pure Python scheduled).
4. Add a `fusion` service for scoring.

---
## 14. Glossary (Simple)
- Image: Template (like a class) for containers.
- Container: Running instance of an image.
- Volume: Persistent data kept outside container filesystem.
- Network: Virtual bridge so containers talk via names (e.g., `postgres`, `redis`).
- Compose: YAML file describing multi-container app.

---
## 15. Minimal Command Cheat Sheet
```zsh
# Build all images
docker compose build

# Start everything (background)
docker compose up -d

# Show status
docker compose ps

# Logs
docker compose logs -f gateway

# Exec into a container
docker compose exec gateway /bin/bash

# Restart one service
docker compose restart vision

# Stop all (keep data)
docker compose down

# Stop all and wipe data
docker compose down -v
```

---
## 16. Verify Postgres & Redis Connectivity (Optional)
Postgres:
```zsh
docker compose exec postgres psql -U omnidev -d omnilens -c '\l'
```
Redis ping:
```zsh
docker compose exec redis redis-cli ping
```
Should return `PONG`.

---
## 17. Safety Notes
- Never commit a real `.env` with secrets.
- Large model pulls can fill Docker disk; clean periodically.
- Keep services minimal while learning—skip Kafka if it feels overwhelming (comment out kafka & zookeeper blocks and remove dependencies).

---
You now have a cautious, step-by-step path to use Docker without rushing. Revisit this doc whenever you forget a command.

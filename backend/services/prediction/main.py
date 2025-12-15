import time
import math
import random
from typing import Optional
from fastapi import FastAPI, Query
from backend.common.config import get_settings
from .models import ForecastRequest, ForecastResponse

PRED_VERSION = "0.1.0"
_app: Optional[FastAPI] = None

def _baseline_risk(region_id: str, horizon_minutes: int) -> float:
    """
    Simple heuristic to produce a plausible risk score [0..100].
    Combines time-of-day effect and horizon decay with random noise.
    """
    now = time.localtime()
    hour = now.tm_hour
    # Rush-hour baseline (7-9, 16-19): higher risk
    rush = 1.0 if (7 <= hour <= 9 or 16 <= hour <= 19) else 0.6
    # Horizon decay: farther horizons reduce certainty/risk
    decay = max(0.3, 1.0 - (horizon_minutes / 240.0))
    # Region modifier (stub): hash-based stable tweak
    mod = (sum(ord(c) for c in region_id) % 20) / 100.0  # 0..0.19
    # Random noise small
    noise = random.uniform(-0.05, 0.05)
    score = (rush * 60 + mod * 100) * decay * (1.0 + noise)
    return max(0.0, min(100.0, score))

def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    app = FastAPI(title="OmniLens Prediction Service", version=PRED_VERSION)

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": PRED_VERSION}

    @app.get("/forecast", response_model=ForecastResponse, tags=["forecast"])
    def forecast(region_id: str = Query("global"), horizon_minutes: int = Query(60, ge=5, le=360)):
        start = time.time()
        risk = _baseline_risk(region_id, horizon_minutes)
        return ForecastResponse(
            region_id=region_id,
            horizon_minutes=horizon_minutes,
            risk_score=round(risk, 2),
            model_version="baseline-heuristic-v1",
            generated_at_ms=int(start * 1000),
            notes="Stub: replace with Prophet/Statsmodels using historical signals",
        )

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-prediction", "version": PRED_VERSION}

    _app = app
    return app

app = create_app()
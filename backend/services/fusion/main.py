from typing import Optional
from fastapi import FastAPI
from .models import FusionScoreRequest, FusionScoreResponse, FusionBreakdown

FUSION_VERSION = "0.1.0"
_app: Optional[FastAPI] = None

# Default modality weights (sum to 1)
DEFAULT_WEIGHTS = {
    "vision": 0.35,
    "nlp": 0.25,
    "audio": 0.15,
    "prediction": 0.25,
}

def _top_score(labels) -> float:
    if not labels:
        return 0.0
    return float(max((ls.score for ls in labels), default=0.0))

def _max_audio(audio_events) -> float:
    if not audio_events:
        return 0.0
    try:
        return float(max(audio_events.values()))
    except Exception:
        return 0.0

def _normalize_weights(weights: dict, present_keys: list[str]) -> dict:
    # Keep only present modality keys
    w = {k: float(weights.get(k, 0.0)) for k in present_keys}
    s = sum(w.values())
    if s <= 0.0:
        # Fall back to uniform among present modalities
        n = max(1, len(present_keys))
        return {k: 1.0 / n for k in present_keys}
    return {k: (v / s) for k, v in w.items()}

def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    app = FastAPI(title="OmniLens Fusion Service", version=FUSION_VERSION)

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": FUSION_VERSION}

    @app.post("/score", response_model=FusionScoreResponse, tags=["fusion"])
    def score(req: FusionScoreRequest):
        # Extract components (scale to 0..100)
        vision_comp = _top_score(req.vision_labels) * 100.0
        nlp_comp = _top_score(req.nlp_labels) * 100.0
        audio_comp = _max_audio(req.audio_events) * 100.0
        pred_comp = float(req.prediction_risk or 0.0)

        present = [k for k, v in {
            "vision": vision_comp,
            "nlp": nlp_comp,
            "audio": audio_comp,
            "prediction": pred_comp,
        }.items() if v > 0.0]

        weights = req.weights or DEFAULT_WEIGHTS
        used_default = req.weights is None
        norm_w = _normalize_weights(weights, present_keys=["vision","nlp","audio","prediction"])

        # Weighted sum
        score_val = (
            vision_comp * norm_w.get("vision", 0.0) +
            nlp_comp * norm_w.get("nlp", 0.0) +
            audio_comp * norm_w.get("audio", 0.0) +
            pred_comp * norm_w.get("prediction", 0.0)
        )
        # Clamp 0..100
        score_val = max(0.0, min(100.0, score_val))

        breakdown = FusionBreakdown(
            vision=round(vision_comp, 2),
            nlp=round(nlp_comp, 2),
            audio=round(audio_comp, 2),
            prediction=round(pred_comp, 2),
        )
        return FusionScoreResponse(
            score=round(score_val, 2),
            breakdown=breakdown,
            used_default_weights=used_default,
            model_version="fusion-heuristic-v1",
        )

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-fusion", "version": FUSION_VERSION}

    _app = app
    return app

app = create_app()

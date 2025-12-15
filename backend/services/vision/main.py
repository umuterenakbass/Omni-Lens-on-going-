import time
import io
import base64
from typing import Optional
import requests
from PIL import Image
from fastapi import FastAPI, HTTPException
from transformers import pipeline

from backend.common.config import get_settings, Settings
from .models import (
    ClassifyImageRequest,
    ClassifyImageResponse,
    LabelScore,
    DEFAULT_LABELS,
)

VISION_VERSION = "0.1.0"
_app: Optional[FastAPI] = None
_classifier = None


def _load_pipeline(settings: Settings):
    global _classifier
    if _classifier is None:
        # Zero-shot image classification using CLIP or similar model.
        # The HF task name 'zero-shot-image-classification' requires transformers >=4.43
        try:
            _classifier = pipeline(
                task="zero-shot-image-classification",
                model=settings.vision_zero_shot_model,
            )
        except Exception as e:  # fallback stub
            _classifier = e  # store exception to report later
    return _classifier


def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    settings = get_settings()
    app = FastAPI(title="OmniLens Vision Service", version=VISION_VERSION)

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": VISION_VERSION}

    @app.post("/classify-image", response_model=ClassifyImageResponse, tags=["inference"])
    def classify(req: ClassifyImageRequest):
        start = time.time()
        labels = req.candidate_labels or DEFAULT_LABELS
        used_default = req.candidate_labels is None

        settings_local = get_settings()
        classifier = _load_pipeline(settings_local)
        if isinstance(classifier, Exception):
            return ClassifyImageResponse(
                model=settings_local.vision_zero_shot_model,
                labels=[],
                inference_ms=int((time.time() - start) * 1000),
                used_default_labels=used_default,
                error=f"Pipeline init failed: {classifier}",
            )

        # Obtain image either from base64 or remote URL
        img = None
        if req.image_base64:
            # Support data URI form: data:image/jpeg;base64,<payload>
            b64_str = req.image_base64.strip()
            if b64_str.startswith("data:image"):
                try:
                    b64_str = b64_str.split(",", 1)[1]
                except Exception:
                    raise HTTPException(status_code=400, detail="Malformed data URI for image_base64")
            # Remove whitespace/newlines
            b64_str = "".join(b64_str.split())
            # Attempt decode with padding fix
            try:
                # Add missing '=' padding if length mod 4 != 0
                missing = len(b64_str) % 4
                if missing:
                    b64_str += "=" * (4 - missing)
                raw = base64.b64decode(b64_str)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Base64 decode error: {e}")
            # Validate image
            try:
                img = Image.open(io.BytesIO(raw))
                img = img.convert("RGB")
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Failed to identify image from base64: {e}")
        elif req.image_url:
            # Robust fetch with headers + small retry loop
            headers = {
                "User-Agent": "Mozilla/5.0 (OmniLens Vision Service)",
                "Accept": "image/*,*/*;q=0.8",
            }
            last_err = None
            for attempt in range(3):
                try:
                    resp = requests.get(
                        req.image_url,
                        timeout=settings_local.request_timeout_seconds,
                        headers=headers,
                    )
                    if resp.status_code == 403 and attempt < 2:
                        # Wait briefly and retry with same headers
                        time.sleep(0.5)
                        continue
                    resp.raise_for_status()
                    img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                    break
                except Exception as e:
                    last_err = e
                    time.sleep(0.3)
            if img is None:
                raise HTTPException(status_code=400, detail=f"Failed to download/process image: {last_err}")
        else:
            raise HTTPException(status_code=400, detail="Provide either image_url or image_base64")

        try:
            outputs = classifier(img, candidate_labels=labels)
        except Exception as e:
            return ClassifyImageResponse(
                model=settings_local.vision_zero_shot_model,
                labels=[],
                inference_ms=int((time.time() - start) * 1000),
                used_default_labels=used_default,
                error=f"Inference error: {e}",
            )

        label_scores = [LabelScore(label=o["label"], score=float(o["score"])) for o in outputs]
        return ClassifyImageResponse(
            model=settings_local.vision_zero_shot_model,
            labels=label_scores,
            inference_ms=int((time.time() - start) * 1000),
            used_default_labels=used_default,
        )

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-vision", "version": VISION_VERSION}

    _app = app
    return app

app = create_app()

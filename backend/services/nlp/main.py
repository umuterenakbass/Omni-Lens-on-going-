import time
from typing import Optional
from fastapi import FastAPI
from transformers import pipeline
from backend.common.config import get_settings, Settings
from .models import (
    SummarizeRequest,
    SummarizeResponse,
    ClassifyTextRequest,
    ClassifyTextResponse,
    LabelScore,
    DEFAULT_TEXT_LABELS,
)

NLP_VERSION = "0.1.0"
_app: Optional[FastAPI] = None
_summarizer = None
_classifier = None

def _load_summarizer(settings: Settings):
    global _summarizer
    if _summarizer is None:
        try:
            _summarizer = pipeline("summarization", model=settings.text_summary_model)
        except Exception as e:
            _summarizer = e
    return _summarizer

def _load_classifier(settings: Settings):
    global _classifier
    if _classifier is None:
        try:
            _classifier = pipeline("zero-shot-classification", model=settings.zero_shot_text_model)
        except Exception as e:
            _classifier = e
    return _classifier

def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    settings = get_settings()
    app = FastAPI(title="OmniLens NLP Service", version=NLP_VERSION)

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": NLP_VERSION}

    @app.post("/summarize", response_model=SummarizeResponse, tags=["inference"])
    def summarize(req: SummarizeRequest):
        start = time.time()
        settings_local = get_settings()
        summarizer = _load_summarizer(settings_local)
        if isinstance(summarizer, Exception):
            return SummarizeResponse(
                summary="",
                model=settings_local.text_summary_model,
                tokens_in=len(req.text.split()),
                tokens_out=0,
                inference_ms=int((time.time() - start) * 1000),
                error=f"Init error: {summarizer}",
            )
        try:
            result = summarizer(req.text, max_length=req.max_length, min_length=req.min_length, do_sample=False)
            summary_text = result[0]["summary_text"] if result else ""
        except Exception as e:
            return SummarizeResponse(
                summary="",
                model=settings_local.text_summary_model,
                tokens_in=len(req.text.split()),
                tokens_out=0,
                inference_ms=int((time.time() - start) * 1000),
                error=f"Inference error: {e}",
            )
        return SummarizeResponse(
            summary=summary_text,
            model=settings_local.text_summary_model,
            tokens_in=len(req.text.split()),
            tokens_out=len(summary_text.split()),
            inference_ms=int((time.time() - start) * 1000),
        )

    @app.post("/classify-text", response_model=ClassifyTextResponse, tags=["inference"])
    def classify(req: ClassifyTextRequest):
        start = time.time()
        settings_local = get_settings()
        classifier = _load_classifier(settings_local)
        labels = req.candidate_labels or DEFAULT_TEXT_LABELS
        used_default = req.candidate_labels is None
        if isinstance(classifier, Exception):
            return ClassifyTextResponse(
                model=settings_local.zero_shot_text_model,
                labels=[],
                used_default_labels=used_default,
                inference_ms=int((time.time() - start) * 1000),
                error=f"Init error: {classifier}",
            )
        try:
            output = classifier(req.text, candidate_labels=labels, multi_label=req.multi_label)
            label_scores = [LabelScore(label=l, score=float(s)) for l, s in zip(output["labels"], output["scores"])]
        except Exception as e:
            return ClassifyTextResponse(
                model=settings_local.zero_shot_text_model,
                labels=[],
                used_default_labels=used_default,
                inference_ms=int((time.time() - start) * 1000),
                error=f"Inference error: {e}",
            )
        return ClassifyTextResponse(
            model=settings_local.zero_shot_text_model,
            labels=label_scores,
            used_default_labels=used_default,
            inference_ms=int((time.time() - start) * 1000),
        )

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-nlp", "version": NLP_VERSION}

    _app = app
    return app

app = create_app()
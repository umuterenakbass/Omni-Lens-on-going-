from typing import List, Dict, Optional
from pydantic import BaseModel, Field

class LabelScore(BaseModel):
    label: str
    score: float = Field(..., ge=0.0, le=1.0)

class FusionScoreRequest(BaseModel):
    vision_labels: Optional[List[LabelScore]] = Field(
        None, description="Zero-shot or detection label scores (0..1)."
    )
    nlp_labels: Optional[List[LabelScore]] = Field(
        None, description="Zero-shot text classification label scores (0..1)."
    )
    audio_events: Optional[Dict[str, float]] = Field(
        None, description="Audio event probabilities (0..1), e.g., {'siren':0.7, 'explosion':0.1}."
    )
    prediction_risk: Optional[float] = Field(
        None, description="Forecast baseline risk in [0..100]."
    )
    weights: Optional[Dict[str, float]] = Field(
        None, description="Modality weights, keys: vision,nlp,audio,prediction."
    )

class FusionBreakdown(BaseModel):
    vision: float
    nlp: float
    audio: float
    prediction: float

class FusionScoreResponse(BaseModel):
    score: float
    breakdown: FusionBreakdown
    used_default_weights: bool
    model_version: str

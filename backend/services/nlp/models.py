from pydantic import BaseModel, Field
from typing import List, Optional

DEFAULT_TEXT_LABELS = ["accident", "fire", "flood", "riot", "earthquake", "infrastructure failure"]

class SummarizeRequest(BaseModel):
    text: str = Field(..., min_length=5)
    max_length: int = 128
    min_length: int = 32

class SummarizeResponse(BaseModel):
    summary: str
    model: str
    tokens_in: int
    tokens_out: int
    inference_ms: int
    error: Optional[str] = None

class ClassifyTextRequest(BaseModel):
    text: str = Field(..., min_length=3)
    candidate_labels: Optional[List[str]] = None
    multi_label: bool = False

class LabelScore(BaseModel):
    label: str
    score: float

class ClassifyTextResponse(BaseModel):
    model: str
    labels: List[LabelScore]
    used_default_labels: bool
    inference_ms: int
    error: Optional[str] = None
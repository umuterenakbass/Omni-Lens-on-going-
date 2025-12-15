from pydantic import BaseModel, Field, HttpUrl
from typing import List, Optional

DEFAULT_LABELS = [
    "traffic accident",
    "fire",
    "flood",
    "smoke",
    "collision",
    "road blockage",
    "vehicle overturned",
]

class ClassifyImageRequest(BaseModel):
    image_url: Optional[HttpUrl] = Field(
        None,
        description="Public HTTP(S) URL of the image to classify. Optional if image_base64 provided.",
    )
    image_base64: Optional[str] = Field(
        None,
        description="Base64 encoded image bytes (JPEG/PNG). Takes precedence if provided.",
    )
    candidate_labels: Optional[List[str]] = Field(
        None,
        description="Optional override list of candidate labels; falls back to default domain labels.",
    )

class LabelScore(BaseModel):
    label: str
    score: float

class ClassifyImageResponse(BaseModel):
    model: str
    labels: List[LabelScore]
    inference_ms: int
    used_default_labels: bool
    error: Optional[str] = None

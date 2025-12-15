from pydantic import BaseModel, Field
from typing import Optional, List

class Incident(BaseModel):
    id: str
    source: str
    type: str
    severity: Optional[int] = Field(None, ge=0, le=100)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    status: str = "new"

class IncidentListResponse(BaseModel):
    incidents: List[Incident]
    count: int

class HealthResponse(BaseModel):
    status: str
    version: str
    time: float

class ConfigSnapshot(BaseModel):
    app_env: str
    app_name: str
    log_level: str
    vision_zero_shot_model: str
    text_summary_model: str
    zero_shot_text_model: str
    sentence_embed_model: str
    asr_model: str
    audio_event_model: str
    default_forecast_horizon_minutes: int
    request_timeout_seconds: int
    max_concurrent_inference: int

class OrchestrateRequest(BaseModel):
    image_url: Optional[str] = None
    text: Optional[str] = None
    candidate_labels: Optional[List[str]] = None
    prediction_baseline: Optional[float] = None

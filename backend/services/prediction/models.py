from pydantic import BaseModel, Field
from typing import Optional

class ForecastRequest(BaseModel):
    region_id: str = Field("global", description="Region identifier (e.g., city or grid id)")
    horizon_minutes: int = Field(60, ge=5, le=360)

class ForecastResponse(BaseModel):
    region_id: str
    horizon_minutes: int
    risk_score: float
    model_version: str
    generated_at_ms: int
    notes: Optional[str] = None
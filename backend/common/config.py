import os
from functools import lru_cache
from typing import Optional
from pydantic import Field, AnyHttpUrl
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

# Load .env if present (development convenience)
load_dotenv()

class Settings(BaseSettings):
    app_env: str = Field("development", alias="APP_ENV")
    app_name: str = Field("omnilens", alias="APP_NAME")
    log_level: str = Field("INFO", alias="LOG_LEVEL")

    database_url: str = Field(..., alias="DATABASE_URL")
    redis_url: str = Field(..., alias="REDIS_URL")
    kafka_broker: str = Field(..., alias="KAFKA_BROKER")

    openweather_api_key: Optional[str] = Field(None, alias="OPENWEATHER_API_KEY")
    newsapi_key: Optional[str] = Field(None, alias="NEWSAPI_KEY")
    usgs_feed_url: Optional[AnyHttpUrl] = Field(None, alias="USGS_FEED_URL")
    gdelt_base_url: Optional[AnyHttpUrl] = Field(None, alias="GDELT_BASE_URL")
    hf_api_token: Optional[str] = Field(None, alias="HF_API_TOKEN")

    vision_zero_shot_model: str = Field("openai/clip-vit-base-patch32", alias="VISION_ZERO_SHOT_MODEL")
    text_summary_model: str = Field("facebook/bart-large-cnn", alias="TEXT_SUMMARY_MODEL")
    zero_shot_text_model: str = Field("facebook/bart-large-mnli", alias="ZERO_SHOT_TEXT_MODEL")
    sentence_embed_model: str = Field("sentence-transformers/all-MiniLM-L6-v2", alias="SENTENCE_EMBED_MODEL")
    asr_model: str = Field("openai/whisper-small", alias="ASR_MODEL")
    audio_event_model: str = Field("laion/clap-htsat-unfused", alias="AUDIO_EVENT_MODEL")

    default_forecast_horizon_minutes: int = Field(60, alias="DEFAULT_FORECAST_HORIZON_MINUTES")

    jwt_secret: Optional[str] = Field(None, alias="JWT_SECRET")
    jwt_alg: str = Field("HS256", alias="JWT_ALG")

    request_timeout_seconds: int = Field(15, alias="REQUEST_TIMEOUT_SECONDS")
    max_concurrent_inference: int = Field(4, alias="MAX_CONCURRENT_INFERENCE")

    class Config:
        case_sensitive = True
        env_file = ".env"  # fallback
        env_prefix = ""  # explicit aliases used above

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[arg-type]

__all__ = ["Settings", "get_settings"]

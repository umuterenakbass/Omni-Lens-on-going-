"""FastAPI Gateway service for OmniLens.
Exposes public API endpoints aggregating multimodal incident intelligence.
"""
__all__ = ["create_app"]

from .main import create_app  # re-export factory

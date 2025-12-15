"""Ingestion microservice: fetch real-world signals and publish to the stream bus."""
from .main import create_app
__all__ = ["create_app"]

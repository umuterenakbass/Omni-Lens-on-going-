"""Signals consumer service: persist raw signals into Postgres for historical analytics."""
from .main import create_app
__all__ = ["create_app"]

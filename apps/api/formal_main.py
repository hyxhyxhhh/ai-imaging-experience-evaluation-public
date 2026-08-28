"""Uvicorn target for the explicit formal local-MVP profile."""

from apps.api.formal_app import create_formal_app
from apps.api.formal_config import FormalApiSettings

app = create_formal_app(settings=FormalApiSettings.from_environment())

__all__ = ["app", "create_formal_app"]

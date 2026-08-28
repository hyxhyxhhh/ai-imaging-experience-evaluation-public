"""Uvicorn target for the explicit company PaaS MySQL Formal Runtime."""

from pathlib import Path

from apps.api.actuator import install_actuator_routes
from apps.api.formal_app import create_formal_app
from apps.api.formal_config import FormalApiSettings
from apps.api.paas_config import PaaSSettings

paas_settings = PaaSSettings.from_environment()
formal_settings = FormalApiSettings.from_environment()
app = create_formal_app(settings=formal_settings)
install_actuator_routes(
    app,
    supervisor_state_path=Path(paas_settings.supervisor_state_path),
)

__all__ = ["app"]

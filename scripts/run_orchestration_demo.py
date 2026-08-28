"""Start the explicit zero-network orchestration profile for local UI verification."""

import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.config import Settings  # noqa: E402
from apps.api.main import create_app  # noqa: E402

SYNTHETIC_PROFILE_SETTINGS = Settings(
    app_env="orchestration_demo",
    dify_provider="fake_orchestration",
    knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
    orchestration_enabled=True,
    provider_user_secret="local-synthetic-provider-user-secret",
)


def main() -> None:
    uvicorn.run(
        create_app(settings=SYNTHETIC_PROFILE_SETTINGS),
        host="127.0.0.1",
        port=8000,
        log_level="info",
    )


if __name__ == "__main__":
    main()

"""Minimal environment configuration for the local Demo."""

import os
from dataclasses import dataclass, field


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.casefold() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    app_env: str = "development"
    demo_mode: bool = True
    model_provider: str = "fake"
    dify_provider: str = "fake"
    knowledge_version: str = "DEMO-KNOWLEDGE-2026-08-04"
    dify_api_base_url: str = ""
    dify_api_key: str = field(default="", repr=False)
    dify_expected_dataset_id: str = ""
    dify_knowledge_status: str = "uncleaned_test"
    orchestration_enabled: bool = False
    provider_user_secret: str = field(default="", repr=False)
    dify_tool_api_enabled: bool = False
    dify_tool_api_token: str = field(default="", repr=False)
    cors_origins: tuple[str, ...] = ("http://127.0.0.1:5173", "http://localhost:5173")

    @property
    def dify_test_profile_enabled(self) -> bool:
        return self.app_env == "dify_test" and self.dify_provider == "dify_test"

    @property
    def orchestration_profile_enabled(self) -> bool:
        return bool(
            self.app_env == "orchestration_demo"
            and self.orchestration_enabled
            and self.dify_provider in {"fake_orchestration", "dify_orchestration"}
            and len(self.provider_user_secret) >= 16
        )

    @property
    def real_orchestration_profile_enabled(self) -> bool:
        return self.orchestration_profile_enabled and self.dify_provider == "dify_orchestration"

    @property
    def tool_api_profile_enabled(self) -> bool:
        return bool(
            self.orchestration_profile_enabled
            and self.dify_tool_api_enabled
            and len(self.dify_tool_api_token) >= 32
            and self.dify_tool_api_token != self.dify_api_key
        )

    @property
    def public_knowledge_status(self) -> str:
        if self.dify_test_profile_enabled or self.real_orchestration_profile_enabled:
            return self.dify_knowledge_status
        if self.orchestration_profile_enabled:
            return "synthetic_orchestration"
        return "demo_fixture"

    @classmethod
    def from_env(cls) -> "Settings":
        app_env = os.getenv("APP_ENV", "development")
        dify_provider = os.getenv("DIFY_PROVIDER", "fake").casefold()
        dify_test_profile_enabled = (
            app_env == "dify_test" and dify_provider == "dify_test"
        )
        default_knowledge_version = (
            "DIFY-UNCLEANED-TEST"
            if dify_test_profile_enabled
            else "DEMO-KNOWLEDGE-2026-08-04"
        )
        return cls(
            app_env=app_env,
            demo_mode=_read_bool("DEMO_MODE", True),
            model_provider=os.getenv("MODEL_PROVIDER", "fake").casefold(),
            dify_provider=dify_provider,
            knowledge_version=os.getenv("KNOWLEDGE_VERSION", default_knowledge_version),
            dify_api_base_url=os.getenv("DIFY_API_BASE_URL", ""),
            dify_api_key=os.getenv("DIFY_API_KEY", ""),
            dify_expected_dataset_id=os.getenv("DIFY_EXPECTED_DATASET_ID", ""),
            dify_knowledge_status=os.getenv(
                "DIFY_KNOWLEDGE_STATUS", "uncleaned_test"
            ).casefold(),
            orchestration_enabled=_read_bool("DIFY_ORCHESTRATION_ENABLED", False),
            provider_user_secret=os.getenv("DIFY_PROVIDER_USER_SECRET", ""),
            dify_tool_api_enabled=_read_bool("DIFY_TOOL_API_ENABLED", False),
            dify_tool_api_token=os.getenv("DIFY_TOOL_API_TOKEN", ""),
        )

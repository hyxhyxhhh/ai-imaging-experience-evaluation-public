"""Explicit local_mvp configuration with no import-time environment access."""

import math
import os
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import SplitResult, urlsplit

from apps.api.intelligent_answering_resources import (
    AdvisorResourceConfigurationError,
    validate_memory_single_worker_deployment,
)
from database.config import DatabaseConfigurationError, DatabaseSettings

FORMAL_DIFY_PROFILE = "local_mvp_dify"
TASK011D_ROUND2_PROFILE = "task011d_round2"
MYSQL_RUNTIME_PROFILE = "local_mvp_mysql"
MYSQL_RUNTIME_SCORING_PROFILE = "local_mvp_mysql_scoring"
MYSQL_RUNTIME_DIFY_PROFILE = "local_mvp_mysql_dify"
PAAS_MYSQL_DIFY_PROFILE = "paas_mysql_dify"
FORMAL_DIFY_API_BASE_URL = "https://dify-service.example.com/v1"
FORMAL_DIFY_DATASET_ID = "afdc4fa9-818c-44d2-a481-f0ec9ed05442"


@dataclass(frozen=True, slots=True)
class FormalApiSettings:
    profile: str
    bind_host: str
    auth_token: str = field(repr=False)
    port: int = 8000
    tool_api_enabled: bool = False
    tool_api_token: str = field(default="", repr=False)
    scoring_enabled: bool = False
    confirmed_results_enabled: bool = False
    dify_formal_enabled: bool = False
    intelligent_advisor_enabled: bool = False
    dify_api_base_url: str = ""
    dify_api_key: str = field(default="", repr=False)
    dify_dataset_id: str = ""
    provider_user_secret: str = field(default="", repr=False)
    advisor_dify_api_base_url: str = field(default="", repr=False)
    advisor_dify_api_key: str = field(default="", repr=False)
    advisor_dify_response_mode: str = "streaming"
    advisor_dataset_id: str = field(default="", repr=False)
    advisor_knowledge_endpoint: str = field(default="", repr=False)
    advisor_knowledge_api_key: str = field(default="", repr=False)
    advisor_public_search_endpoint: str = field(default="", repr=False)
    advisor_public_search_api_key: str = field(default="", repr=False)
    advisor_cursor_signing_key: str = field(default="", repr=False)
    advisor_model_version: str = field(default="", repr=False)
    advisor_store_mode: str = "memory_single_worker"
    advisor_worker_count: int = 1
    advisor_confirmed_timeout_seconds: float = 5.0
    advisor_knowledge_timeout_seconds: float = 8.0
    advisor_public_search_timeout_seconds: float = 8.0
    advisor_dify_timeout_seconds: float = 30.0
    tenant_key: str = "local-mvp"
    user_key: str = "local-mvp-principal"
    scoring_source_scope_name: str = "本地 MVP 范围"
    scoring_source_classification: str = "S1"
    knowledge_version: str = "MVP-KNOWLEDGE-V1"
    build_version: str = "0.2.0-local-mvp"
    database: DatabaseSettings | None = None
    mysql_runtime_url: str | None = field(default=None, repr=False)
    mysql_company_test_approved: bool = False
    configuration_error: str | None = None
    dispatcher_enabled: bool = True
    # Rich Dify answers routinely take more than 15 seconds, while the public
    # command monitor remains bounded at 60 seconds. Keep enough headroom for
    # the persisted timeout/retry state to reach the browser first.
    gateway_timeout_seconds: float = 45.0
    dispatcher_lease_seconds: float = 55.0
    dispatcher_poll_interval_seconds: float = 0.2
    cors_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )

    @property
    def configured(self) -> bool:
        return self.configuration_error is None and (
            self.database is not None or self.mysql_runtime_url is not None
        )

    @property
    def persistence_backend(self) -> str:
        """Return the explicitly configured formal persistence backend.

        MySQL is deliberately opt-in.  A MySQL profile with an invalid URL is
        unconfigured; it never falls back to the PostgreSQL setting.
        """

        return "mysql_runtime" if self.mysql_runtime_url is not None else "postgresql"

    @classmethod
    def from_environment(cls) -> "FormalApiSettings":
        profile = os.environ.get("APP_ENV", "")
        if profile not in {
            "local_mvp",
            "local_mvp_scoring",
            FORMAL_DIFY_PROFILE,
            TASK011D_ROUND2_PROFILE,
            MYSQL_RUNTIME_PROFILE,
            MYSQL_RUNTIME_SCORING_PROFILE,
            MYSQL_RUNTIME_DIFY_PROFILE,
            PAAS_MYSQL_DIFY_PROFILE,
        }:
            return cls(
                profile=profile or "unconfigured",
                bind_host="127.0.0.1",
                auth_token="",
                configuration_error="LOCAL_MVP_PROFILE_REQUIRED",
                dispatcher_enabled=False,
            )
        bind_host = os.environ.get("LOCAL_MVP_BIND_HOST", "127.0.0.1")
        auth_token = os.environ.get("LOCAL_MVP_AUTH_TOKEN", "")
        raw_port = os.environ.get("LOCAL_MVP_PORT", "8000")
        try:
            port = int(raw_port)
        except ValueError:
            port = 0
        tool_api_enabled = _read_bool("DIFY_TOOL_API_ENABLED", False)
        tool_api_token = os.environ.get("DIFY_TOOL_API_TOKEN", "")
        mysql_runtime_profile = profile in {
            MYSQL_RUNTIME_PROFILE,
            MYSQL_RUNTIME_SCORING_PROFILE,
            MYSQL_RUNTIME_DIFY_PROFILE,
            PAAS_MYSQL_DIFY_PROFILE,
        }
        mysql_company_test_approved = False
        paas_profile = profile == PAAS_MYSQL_DIFY_PROFILE
        dify_formal_enabled = profile in {
            FORMAL_DIFY_PROFILE,
            MYSQL_RUNTIME_DIFY_PROFILE,
            PAAS_MYSQL_DIFY_PROFILE,
        }
        intelligent_advisor_enabled = profile == TASK011D_ROUND2_PROFILE
        scoring_enabled = profile in {
            "local_mvp_scoring",
            FORMAL_DIFY_PROFILE,
            MYSQL_RUNTIME_SCORING_PROFILE,
            MYSQL_RUNTIME_DIFY_PROFILE,
            PAAS_MYSQL_DIFY_PROFILE,
        }
        confirmed_results_enabled = scoring_enabled or intelligent_advisor_enabled
        scoring_scope_name = os.environ.get("LOCAL_MVP_SCORING_SCOPE_NAME", "").strip()
        scoring_classification = os.environ.get("LOCAL_MVP_SCORING_CLASSIFICATION", "").strip()
        dify_api_base_url = (
            os.environ.get("DIFY_API_BASE_URL", "").rstrip("/") if dify_formal_enabled else ""
        )
        dify_api_key = os.environ.get("DIFY_API_KEY", "") if dify_formal_enabled else ""
        dify_dataset_id = (
            os.environ.get("DIFY_EXPECTED_DATASET_ID", "") if dify_formal_enabled else ""
        )
        provider_user_secret = os.environ.get(
            (
                "TASK011D_PROVIDER_USER_SECRET"
                if intelligent_advisor_enabled
                else "DIFY_PROVIDER_USER_SECRET"
            ),
            "",
        )
        advisor_dify_api_base_url = ""
        advisor_dify_api_key = ""
        advisor_dify_response_mode = "streaming"
        advisor_dataset_id = ""
        advisor_knowledge_endpoint = ""
        advisor_knowledge_api_key = ""
        advisor_public_search_endpoint = ""
        advisor_public_search_api_key = ""
        advisor_cursor_signing_key = ""
        advisor_model_version = ""
        advisor_store_mode = "memory_single_worker"
        advisor_worker_count = 1
        advisor_confirmed_timeout_seconds = 5.0
        advisor_knowledge_timeout_seconds = 8.0
        advisor_public_search_timeout_seconds = 8.0
        advisor_dify_timeout_seconds = 30.0
        gateway_timeout_seconds = 45.0
        dispatcher_lease_seconds = 55.0
        if intelligent_advisor_enabled:
            advisor_dify_api_base_url = os.environ.get("TASK011D_DIFY_API_BASE_URL", "").rstrip("/")
            advisor_dify_api_key = os.environ.get("TASK011D_DIFY_API_KEY", "")
            advisor_dify_response_mode = os.environ.get(
                "TASK011D_DIFY_RESPONSE_MODE", "streaming"
            ).strip()
            advisor_dataset_id = os.environ.get("TASK011D_DATASET_ID", "").strip()
            advisor_knowledge_endpoint = os.environ.get("TASK011D_KNOWLEDGE_ENDPOINT", "").rstrip(
                "/"
            )
            advisor_knowledge_api_key = os.environ.get("TASK011D_KNOWLEDGE_API_KEY", "")
            advisor_public_search_endpoint = os.environ.get(
                "TASK011D_PUBLIC_SEARCH_ENDPOINT", ""
            ).rstrip("/")
            advisor_public_search_api_key = os.environ.get("TASK011D_PUBLIC_SEARCH_API_KEY", "")
            advisor_cursor_signing_key = os.environ.get("TASK011D_CURSOR_SIGNING_KEY", "")
            advisor_model_version = os.environ.get("TASK011D_MODEL_VERSION", "").strip()
            advisor_store_mode = os.environ.get(
                "TASK011D_COLLECTION_STORE_MODE", "memory_single_worker"
            ).strip()
            try:
                advisor_worker_count = int(os.environ.get("TASK011D_WORKER_COUNT", "1"))
                advisor_confirmed_timeout_seconds = float(
                    os.environ.get("TASK011D_CONFIRMED_TIMEOUT_SECONDS", "5")
                )
                advisor_knowledge_timeout_seconds = float(
                    os.environ.get("TASK011D_KNOWLEDGE_TIMEOUT_SECONDS", "8")
                )
                advisor_public_search_timeout_seconds = float(
                    os.environ.get("TASK011D_PUBLIC_SEARCH_TIMEOUT_SECONDS", "8")
                )
                advisor_dify_timeout_seconds = float(
                    os.environ.get("TASK011D_DIFY_TIMEOUT_SECONDS", "30")
                )
                gateway_timeout_seconds = float(
                    os.environ.get("TASK011D_TOTAL_TIMEOUT_SECONDS", "45")
                )
                dispatcher_lease_seconds = float(
                    os.environ.get("TASK011D_DISPATCH_LEASE_SECONDS", "55")
                )
            except ValueError:
                advisor_worker_count = 0
                advisor_confirmed_timeout_seconds = 0
                advisor_knowledge_timeout_seconds = 0
                advisor_public_search_timeout_seconds = 0
                advisor_dify_timeout_seconds = 0
                gateway_timeout_seconds = 0
                dispatcher_lease_seconds = 0
        error: str | None = None
        database: DatabaseSettings | None = None
        if paas_profile and bind_host != "0.0.0.0":
            error = "PAAS_BIND_HOST_INVALID"
        elif not paas_profile and bind_host != "127.0.0.1":
            error = "LOCAL_MVP_LOOPBACK_REQUIRED"
        elif paas_profile and not 8080 <= port <= 8089:
            error = "PAAS_PORT_INVALID"
        elif not 1 <= port <= 65_535:
            error = "LOCAL_MVP_PORT_INVALID"
        elif len(auth_token) < 32:
            error = "LOCAL_MVP_AUTH_REQUIRED"
        elif tool_api_enabled and (len(tool_api_token) < 32 or tool_api_token == auth_token):
            error = "DIFY_TOOL_AUTH_INVALID"
        elif confirmed_results_enabled and (
            not scoring_scope_name or scoring_classification not in {"S1", "S2", "S3", "S4"}
        ):
            error = "LOCAL_MVP_SCORING_AUTHORITY_INVALID"
        elif dify_formal_enabled and (
            dify_api_base_url != FORMAL_DIFY_API_BASE_URL
            or dify_dataset_id != FORMAL_DIFY_DATASET_ID
            or not dify_api_key
            or len(provider_user_secret) < 16
        ):
            error = "FORMAL_DIFY_CONFIG_INVALID"
        elif intelligent_advisor_enabled and not _task011d_worker_boundary_valid(
            advisor_worker_count
        ):
            error = "ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED"
        elif intelligent_advisor_enabled and not _valid_task011d_configuration(
            dify_api_base_url=advisor_dify_api_base_url,
            dify_api_key=advisor_dify_api_key,
            response_mode=advisor_dify_response_mode,
            dataset_id=advisor_dataset_id,
            knowledge_endpoint=advisor_knowledge_endpoint,
            knowledge_api_key=advisor_knowledge_api_key,
            public_search_endpoint=advisor_public_search_endpoint,
            public_search_api_key=advisor_public_search_api_key,
            cursor_signing_key=advisor_cursor_signing_key,
            provider_user_secret=provider_user_secret,
            model_version=advisor_model_version,
            store_mode=advisor_store_mode,
            worker_count=advisor_worker_count,
            source_timeouts=(
                advisor_confirmed_timeout_seconds,
                advisor_knowledge_timeout_seconds,
                advisor_public_search_timeout_seconds,
            ),
            dify_timeout_seconds=advisor_dify_timeout_seconds,
            total_timeout_seconds=gateway_timeout_seconds,
            lease_seconds=dispatcher_lease_seconds,
        ):
            error = "TASK011D_ROUND2_CONFIG_INVALID"
        elif mysql_runtime_profile:
            mysql_runtime_url = os.environ.get("MYSQL_RUNTIME_URL", "").strip()
            if not mysql_runtime_url:
                error = "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"
            else:
                # The engine constructor repeats this validation.  Keep it at
                # configuration time as well, so readiness cannot advertise a
                # PostgreSQL fallback for a malformed MySQL setting.
                parsed_mysql = urlsplit(mysql_runtime_url)
                mysql_company_test_approved = _company_mysql_target_matches(parsed_mysql)
                if (
                    parsed_mysql.scheme != "mysql+aiomysql"
                    or (parsed_mysql.hostname != "127.0.0.1" and not mysql_company_test_approved)
                    or not parsed_mysql.path.strip("/")
                ):
                    error = "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"
                else:
                    database = None
        else:
            try:
                database = DatabaseSettings.from_environment()
            except DatabaseConfigurationError:
                error = "LOCAL_MVP_DATABASE_CONFIG_INVALID"
        return cls(
            profile=profile,
            bind_host=bind_host,
            auth_token=auth_token,
            port=port,
            tenant_key=os.environ.get("LOCAL_MVP_TENANT_KEY", "local-mvp"),
            user_key=os.environ.get("LOCAL_MVP_USER_KEY", "local-mvp-principal"),
            scoring_source_scope_name=scoring_scope_name,
            scoring_source_classification=scoring_classification,
            knowledge_version=os.environ.get("KNOWLEDGE_VERSION", "MVP-KNOWLEDGE-V1"),
            build_version=os.environ.get("APP_BUILD_VERSION", "0.2.0-local-mvp"),
            database=database,
            mysql_runtime_url=(
                os.environ.get("MYSQL_RUNTIME_URL", "").strip()
                if mysql_runtime_profile and error is None
                else None
            ),
            mysql_company_test_approved=mysql_company_test_approved,
            configuration_error=error,
            dispatcher_enabled=_read_bool("LOCAL_MVP_DISPATCHER_ENABLED", True),
            tool_api_enabled=tool_api_enabled,
            tool_api_token=tool_api_token,
            scoring_enabled=scoring_enabled,
            confirmed_results_enabled=confirmed_results_enabled,
            dify_formal_enabled=dify_formal_enabled,
            intelligent_advisor_enabled=intelligent_advisor_enabled,
            dify_api_base_url=dify_api_base_url,
            dify_api_key=dify_api_key,
            dify_dataset_id=dify_dataset_id,
            provider_user_secret=provider_user_secret,
            advisor_dify_api_base_url=advisor_dify_api_base_url,
            advisor_dify_api_key=advisor_dify_api_key,
            advisor_dify_response_mode=advisor_dify_response_mode,
            advisor_dataset_id=advisor_dataset_id,
            advisor_knowledge_endpoint=advisor_knowledge_endpoint,
            advisor_knowledge_api_key=advisor_knowledge_api_key,
            advisor_public_search_endpoint=advisor_public_search_endpoint,
            advisor_public_search_api_key=advisor_public_search_api_key,
            advisor_cursor_signing_key=advisor_cursor_signing_key,
            advisor_model_version=advisor_model_version,
            advisor_store_mode=advisor_store_mode,
            advisor_worker_count=advisor_worker_count,
            advisor_confirmed_timeout_seconds=advisor_confirmed_timeout_seconds,
            advisor_knowledge_timeout_seconds=advisor_knowledge_timeout_seconds,
            advisor_public_search_timeout_seconds=advisor_public_search_timeout_seconds,
            advisor_dify_timeout_seconds=advisor_dify_timeout_seconds,
            gateway_timeout_seconds=gateway_timeout_seconds,
            dispatcher_lease_seconds=dispatcher_lease_seconds,
        )

    @classmethod
    def for_openapi(cls) -> "FormalApiSettings":
        return cls(
            profile="openapi",
            bind_host="127.0.0.1",
            auth_token="openapi-contract-token-not-used-runtime",
            configuration_error="OPENAPI_SCHEMA_ONLY",
            dispatcher_enabled=False,
        )


def _read_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.casefold() in {"1", "true", "yes", "on"}


def _company_mysql_target_matches(parsed: SplitResult) -> bool:
    """Require an exact, explicit match to the approved company-test target."""

    if os.environ.get("MYSQL_COMPANY_TEST_APPROVED") != "YES":
        return False
    expected_host = os.environ.get("MYSQL_COMPANY_TEST_HOST", "").strip()
    expected_port = os.environ.get("MYSQL_COMPANY_TEST_PORT", "").strip()
    expected_database = os.environ.get("MYSQL_COMPANY_TEST_DATABASE", "").strip()
    try:
        port = str(parsed.port or 3306)
        database = parsed.path.strip("/")
        host = parsed.hostname or ""
    except (AttributeError, ValueError):
        return False
    return bool(
        expected_host
        and expected_port
        and expected_database
        and host.casefold() == expected_host.casefold()
        and port == expected_port
        and database == expected_database
    )


def _valid_task011d_configuration(
    *,
    dify_api_base_url: str,
    dify_api_key: str,
    response_mode: str,
    dataset_id: str,
    knowledge_endpoint: str,
    knowledge_api_key: str,
    public_search_endpoint: str,
    public_search_api_key: str,
    cursor_signing_key: str,
    provider_user_secret: str,
    model_version: str,
    store_mode: str,
    worker_count: int,
    source_timeouts: tuple[float, float, float],
    dify_timeout_seconds: float,
    total_timeout_seconds: float,
    lease_seconds: float,
) -> bool:
    all_timeouts = (*source_timeouts, dify_timeout_seconds, total_timeout_seconds, lease_seconds)
    if (
        response_mode not in {"streaming", "blocking"}
        or not _single_provider_id(dataset_id)
        or len(dify_api_key) < 16
        or len(knowledge_api_key) < 16
        or len(public_search_api_key) < 16
        or len(cursor_signing_key) < 32
        or len(provider_user_secret) < 16
        or not 1 <= len(model_version) <= 120
        or store_mode != "memory_single_worker"
        or worker_count != 1
        or any(not math.isfinite(timeout) for timeout in all_timeouts)
        or any(timeout <= 0 or timeout > 120 for timeout in source_timeouts)
        or not 0 < dify_timeout_seconds <= 120
        or not 0 < total_timeout_seconds <= 300
        or not 0 < lease_seconds <= 360
        or total_timeout_seconds < max(source_timeouts) + dify_timeout_seconds + 1
        or lease_seconds < total_timeout_seconds + 5
        or not _read_bool("TASK011D_CHATFLOW_MEMORY_DISABLED", False)
        or not _read_bool("TASK011D_CHATFLOW_RETRY_DISABLED", False)
        or (
            response_mode == "blocking"
            and not _read_bool("TASK011D_BLOCKING_CONTRACT_CONFIRMED", False)
        )
    ):
        return False
    return all(
        _safe_https_endpoint(value)
        for value in (
            dify_api_base_url,
            knowledge_endpoint,
            public_search_endpoint,
        )
    )


def _single_provider_id(value: str) -> bool:
    return (
        3 <= len(value) <= 128
        and value.isascii()
        and all(character.isalnum() or character in "._-" for character in value)
        and not any(separator in value for separator in (",", ";", " ", "\t", "\n"))
    )


def _safe_https_endpoint(value: str) -> bool:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return False
    host = parsed.hostname.casefold()
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return False
    try:
        address = ip_address(host)
    except ValueError:
        return True
    return address.is_global


def _task011d_worker_boundary_valid(worker_count: int) -> bool:
    try:
        validate_memory_single_worker_deployment(worker_count=worker_count)
    except AdvisorResourceConfigurationError:
        return False
    return True

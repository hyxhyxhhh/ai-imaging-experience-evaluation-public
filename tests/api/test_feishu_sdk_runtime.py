"""Offline proofs for the isolated lark-oapi runtime and credential gates."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, Literal, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.feishu_worker import main as worker_main
from apps.feishu_worker.config import (
    FeishuWorkerConfigurationError,
    FeishuWorkerSettings,
)
from apps.feishu_worker.runtime import (
    FEISHU_WORKER_EXIT_OUTBOUND_FAILED,
    FEISHU_WORKER_EXIT_OUTBOUND_STOPPED,
    FEISHU_WORKER_EXIT_WS_FAILED,
    FEISHU_WORKER_EXIT_WS_STOPPED,
    FeishuWorkerRuntime,
    build_feishu_worker_runtime,
)
from contracts.feishu import FeishuCallbackAck, FeishuIngressDecision
from provider_adapters.feishu_fake import offline_sdk_marshaller
from provider_adapters.feishu_sdk import (
    AsyncioThreadBridge,
    FeishuSdkCallbackRetry,
    FeishuSdkRuntimeError,
    LarkSdkBindings,
    OfficialFeishuMessageCallback,
    build_lark_event_handler,
    build_lark_ws_client,
)
from scripts import run_feishu_worker as worker_entrypoint
from tests.contracts.test_feishu_contracts import official_sdk_event

ROOT = Path(__file__).resolve().parents[2]


def test_outbound_operational_logging_is_idempotent_and_payload_free(
    capsys: pytest.CaptureFixture[str],
) -> None:
    loggers = [logging.getLogger(name) for name in worker_main._OUTBOUND_LOGGERS]
    original = [(list(logger.handlers), logger.level, logger.propagate) for logger in loggers]
    logger = loggers[0]
    try:
        for item in loggers:
            item.handlers.clear()
        worker_main._configure_outbound_logging()
        worker_main._configure_outbound_logging()
        logger.info(
            "FEISHU_OUTBOUND_PROJECTION_CYCLE_COMPLETED duration_seconds=0.1 backlog_depth=2"
        )
        output = capsys.readouterr().err
        assert output.count("FEISHU_OUTBOUND_PROJECTION_CYCLE_COMPLETED") == 1
        assert "backlog_depth=2" in output
        assert "token" not in output.lower()
    finally:
        for item, (handlers, level, propagate) in zip(loggers, original, strict=True):
            item.handlers[:] = handlers
            item.setLevel(level)
            item.propagate = propagate


class _GuardedEnvironment(Mapping[str, str]):
    def __init__(self, values: dict[str, str], forbidden: set[str]) -> None:
        self._values = values
        self.forbidden = forbidden
        self.accessed: list[str] = []

    def __getitem__(self, key: str) -> str:
        self.accessed.append(key)
        if key in self.forbidden:
            raise AssertionError(f"unexpected credential read: {key}")
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _enabled_environment(**updates: str) -> dict[str, str]:
    values = {
        "APP_ENV": "feishu_worker",
        "FEISHU_WORKER_ENABLED": "true",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_APP_ID": "cli_synthetic",
        "FEISHU_APP_SECRET": "synthetic-secret-never-real",
        "FEISHU_WS_CONNECTION_COUNT": "1",
        "DB_URL": (
            "postgresql+psycopg://synthetic_user:synthetic_password@"
            "synthetic-host.example/synthetic_db?sslmode=require"
        ),
        "DB_SSL_MODE": "require",
    }
    values.update(updates)
    return values


def test_disabled_profiles_do_not_read_credentials_or_construct_sdk() -> None:
    guarded = _GuardedEnvironment(
        {"APP_ENV": "development", "FEISHU_WORKER_ENABLED": "true"},
        {"FEISHU_APP_ID", "FEISHU_APP_SECRET", "DB_URL"},
    )
    settings = FeishuWorkerSettings.from_environment(guarded)
    assert settings.enabled is False
    runtime = build_feishu_worker_runtime(settings)
    runtime.run()
    assert not set(guarded.accessed).intersection(guarded.forbidden)


def test_default_cli_starts_disabled_without_sdk_or_credentials() -> None:
    environment = os.environ.copy()
    environment.update(
        {
            "APP_ENV": "development",
            "FEISHU_WORKER_ENABLED": "true",
            "FEISHU_APP_ID": "must-not-be-read",
            "FEISHU_APP_SECRET": "must-not-be-read",
            "DB_URL": "must-not-be-read",
        }
    )
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_feishu_worker.py")],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout.strip() == "FEISHU_WORKER_DISABLED"
    assert completed.stderr == ""
    assert "must-not-be-read" not in completed.stdout + completed.stderr


def test_worker_entrypoint_installs_windows_selector_before_runtime() -> None:
    events: list[str] = []
    policy = cast(asyncio.AbstractEventLoopPolicy, object())

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        return policy

    def setter(value: asyncio.AbstractEventLoopPolicy) -> None:
        events.append("set" if value is policy else "unexpected")

    def runner() -> int:
        events.append("runtime")
        return 0

    assert (
        worker_entrypoint._run_with_event_loop_policy(
            platform_name="win32",
            policy_factory=factory,
            policy_setter=setter,
            runner=runner,
        )
        == 0
    )
    assert events == ["factory", "set", "runtime"]


def test_worker_entrypoint_non_windows_does_not_install_policy() -> None:
    events: list[str] = []

    def forbidden_factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        return cast(asyncio.AbstractEventLoopPolicy, object())

    def forbidden_setter(value: asyncio.AbstractEventLoopPolicy) -> None:
        del value
        events.append("set")

    def runner() -> int:
        events.append("runtime")
        return 0

    assert (
        worker_entrypoint._run_with_event_loop_policy(
            platform_name="linux",
            policy_factory=forbidden_factory,
            policy_setter=forbidden_setter,
            runner=runner,
        )
        == 0
    )
    assert events == ["runtime"]


@pytest.mark.parametrize("failure_at", ["factory", "setter"])
def test_worker_entrypoint_policy_failure_is_fixed_and_skips_runtime(
    failure_at: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime_called = False

    def factory() -> asyncio.AbstractEventLoopPolicy:
        if failure_at == "factory":
            raise RuntimeError("synthetic private detail")
        return cast(asyncio.AbstractEventLoopPolicy, object())

    def setter(policy: asyncio.AbstractEventLoopPolicy) -> None:
        del policy
        if failure_at == "setter":
            raise RuntimeError("synthetic private detail")

    def runner() -> int:
        nonlocal runtime_called
        runtime_called = True
        return 0

    assert (
        worker_entrypoint._run_with_event_loop_policy(
            platform_name="win32",
            policy_factory=factory,
            policy_setter=setter,
            runner=runner,
        )
        == 2
    )
    captured = capsys.readouterr()
    assert captured.out == "FEISHU_WORKER_EVENT_LOOP_POLICY_FAILED\n"
    assert captured.err == ""
    assert runtime_called is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows runtime proof")
def test_worker_selector_policy_reaches_asyncio_thread_bridge() -> None:
    previous = asyncio.get_event_loop_policy()
    bridge = AsyncioThreadBridge()

    async def loop_kind() -> str:
        return type(asyncio.get_running_loop()).__name__

    try:
        worker_entrypoint._install_windows_selector_event_loop_policy()
        bridge.start()
        assert "Selector" in bridge.call(loop_kind(), timeout=1.0)
    finally:
        bridge.close()
        asyncio.set_event_loop_policy(previous)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows subprocess proof")
def test_worker_script_subprocess_creates_selector_bridge_before_runtime(
    tmp_path: Path,
) -> None:
    sitecustomize = tmp_path / "sitecustomize.py"
    sitecustomize.write_text(
        """
import asyncio
import sys
import types

module = types.ModuleType("apps.feishu_worker.main")
def main():
    from provider_adapters.feishu_sdk import AsyncioThreadBridge
    bridge = AsyncioThreadBridge()
    async def loop_kind():
        return type(asyncio.get_running_loop()).__name__
    bridge.start()
    try:
        print("LOOP=" + bridge.call(loop_kind(), timeout=1.0))
    finally:
        bridge.close()
    return 0
module.main = main
sys.modules["apps.feishu_worker.main"] = module
""".lstrip(),
        encoding="utf-8",
    )
    environment = os.environ.copy()
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(tmp_path), str(ROOT), existing_pythonpath) if item
    )
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_feishu_worker.py")],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stderr == ""
    assert completed.stdout.startswith("LOOP=")
    assert "Selector" in completed.stdout


def test_settings_redact_entire_database_and_secret_from_repr_and_errors() -> None:
    environment = _enabled_environment()
    settings = FeishuWorkerSettings.from_environment(environment)
    rendered = repr(settings) + str(settings)
    for forbidden in (
        "synthetic_user",
        "synthetic_password",
        "synthetic-host.example",
        "sslmode=require",
        "synthetic-secret-never-real",
    ):
        assert forbidden not in rendered
    assert "database='[REDACTED]'" in rendered

    invalid = _enabled_environment(
        DB_URL=(
            "postgresql+psycopg://synthetic_user:synthetic_password@"
            "[synthetic-host.example/synthetic_db?hidden=query"
        )
    )
    with pytest.raises(FeishuWorkerConfigurationError) as caught:
        FeishuWorkerSettings.from_environment(invalid)
    failure = repr(caught.value) + str(caught.value)
    assert caught.value.__cause__ is None
    for forbidden in (
        "synthetic_user",
        "synthetic_password",
        "synthetic-host.example",
        "hidden=query",
    ):
        assert forbidden not in failure


def test_worker_rejects_sslmode_allow_even_when_url_and_field_match() -> None:
    environment = _enabled_environment()
    environment["DB_URL"] = environment["DB_URL"].replace(
        "sslmode=require",
        "sslmode=allow",
    )
    environment["DB_SSL_MODE"] = "allow"
    with pytest.raises(FeishuWorkerConfigurationError):
        FeishuWorkerSettings.from_environment(environment)


def test_connection_limit_accepts_fifty_and_rejects_fifty_one() -> None:
    accepted = FeishuWorkerSettings.from_environment(
        _enabled_environment(FEISHU_WS_CONNECTION_COUNT="50")
    )
    assert accepted.configured_connection_count == 50
    with pytest.raises(FeishuWorkerConfigurationError, match="outside the allowed range"):
        FeishuWorkerSettings.from_environment(_enabled_environment(FEISHU_WS_CONNECTION_COUNT="51"))


def test_mysql_runtime_worker_profile_is_explicit_and_never_constructs_postgresql() -> None:
    settings = FeishuWorkerSettings.from_environment(
        _enabled_environment(
            APP_ENV="feishu_worker_mysql_runtime",
            MYSQL_RUNTIME_URL=(
                "mysql+aiomysql://synthetic_user:synthetic_password@127.0.0.1:33307/"
                "synthetic_runtime"
            ),
        )
    )
    assert settings.persistence_backend == "mysql_runtime"
    assert settings.database is None
    assert settings.mysql_runtime_url is not None
    rendered = repr(settings)
    assert "synthetic_password" not in rendered
    runtime = build_feishu_worker_runtime(settings, bindings=_bindings())
    assert runtime._engine is not None
    assert runtime._engine.dialect.name == "mysql"
    asyncio.run(runtime._engine.dispose())


def test_mysql_runtime_worker_allows_only_exact_approved_company_test_target() -> None:
    environment = _enabled_environment(
        APP_ENV="feishu_worker_mysql_runtime",
        MYSQL_RUNTIME_URL=(
            "mysql+aiomysql://synthetic_user:synthetic_password@"
            "company-test.example:3306/company_runtime"
        ),
        MYSQL_COMPANY_TEST_HOST="company-test.example",
        MYSQL_COMPANY_TEST_PORT="3306",
        MYSQL_COMPANY_TEST_DATABASE="company_runtime",
    )
    with pytest.raises(FeishuWorkerConfigurationError, match="MYSQL_RUNTIME_URL is invalid"):
        FeishuWorkerSettings.from_environment(environment)

    environment["MYSQL_COMPANY_TEST_APPROVED"] = "YES"
    settings = FeishuWorkerSettings.from_environment(environment)
    assert settings.persistence_backend == "mysql_runtime"
    assert settings.mysql_company_test_approved is True

    environment["MYSQL_COMPANY_TEST_DATABASE"] = "wrong_database"
    with pytest.raises(FeishuWorkerConfigurationError, match="MYSQL_RUNTIME_URL is invalid"):
        FeishuWorkerSettings.from_environment(environment)


@pytest.mark.parametrize("missing", ["FEISHU_APP_ID", "FEISHU_APP_SECRET", "DB_URL"])
def test_enabled_profile_missing_required_credentials_fails_closed(missing: str) -> None:
    environment = _enabled_environment()
    environment[missing] = ""
    with pytest.raises(FeishuWorkerConfigurationError):
        FeishuWorkerSettings.from_environment(environment)


class _Target:
    def __init__(
        self,
        *,
        status: Literal["accepted", "replayed", "ignored", "rejected", "retry"] = ("accepted"),
        delay: float = 0,
    ) -> None:
        self.status = status
        self.delay = delay
        self.received = 0
        self.rejected = 0

    async def receive(self, event: object) -> FeishuCallbackAck:
        self.received += 1
        await asyncio.sleep(self.delay)
        envelope = cast(Any, event)
        decisions = {
            "accepted": FeishuIngressDecision.ACCEPTED,
            "replayed": FeishuIngressDecision.EVENT_REPLAYED,
            "ignored": FeishuIngressDecision.GROUP_NOT_MENTIONED,
            "rejected": FeishuIngressDecision.UNKNOWN_APP,
            "retry": FeishuIngressDecision.CALLBACK_BUDGET_EXCEEDED,
        }
        has_command = self.status in {"accepted", "replayed"}
        return FeishuCallbackAck(
            status=self.status,
            event_id=envelope.header.event_id,
            message_id=envelope.event.message.message_id,
            trace_id="trace-synthetic",
            decision=decisions[self.status],
            conversation_id=("conversation-synthetic" if has_command else None),
            command_id=("command-synthetic" if has_command else None),
        )

    async def reject_invalid(self, **kwargs: object) -> FeishuCallbackAck:
        del kwargs
        self.rejected += 1
        return FeishuCallbackAck(
            status="rejected",
            trace_id="trace-synthetic",
            decision=FeishuIngressDecision.INVALID_EVENT,
        )


class _Json:
    calls: ClassVar[list[object]] = []

    @classmethod
    def marshal(cls, value: object) -> str:
        cls.calls.append(value)
        return json.dumps(offline_sdk_marshaller(value), separators=(",", ":"))


def _sdk_event() -> object:
    return official_sdk_event(
        {
            "schema": "2.0",
            "header": {
                "event_id": "evt_synthetic",
                "event_type": "im.message.receive_v1",
                "create_time": "1786377600000",
                "token": "synthetic-transport-token",
                "app_id": "cli_synthetic",
                "tenant_key": "tenant_synthetic",
            },
            "event": {
                "sender": {
                    "sender_id": {"open_id": "ou_synthetic_user"},
                    "sender_type": "user",
                    "tenant_key": "tenant_synthetic",
                },
                "message": {
                    "message_id": "om_synthetic",
                    "create_time": 1786377600000,
                    "chat_id": "oc_synthetic",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": '{"text":"hello"}',
                    "mentions": [],
                },
            },
        }
    )


@pytest.mark.asyncio
async def test_sync_callback_uses_official_marshaller_from_an_active_event_loop() -> None:
    bridge = AsyncioThreadBridge()
    bridge.start()
    event = _sdk_event()
    try:
        callback = OfficialFeishuMessageCallback(
            _Target(),
            lark_module=SimpleNamespace(JSON=_Json),
            bridge=bridge,
        )
        callback(event)
    finally:
        bridge.close()
    assert _Json.calls[-1] is event


@pytest.mark.parametrize("status", ["accepted", "replayed", "ignored", "rejected"])
def test_non_retry_callback_outcomes_return_normally(
    status: Literal["accepted", "replayed", "ignored", "rejected"],
) -> None:
    bridge = AsyncioThreadBridge()
    bridge.start()
    target = _Target(status=status)
    try:
        OfficialFeishuMessageCallback(
            target,
            lark_module=SimpleNamespace(JSON=_Json),
            bridge=bridge,
        )(_sdk_event())
    finally:
        bridge.close()
    assert target.received == 1


def test_unknown_nonempty_sdk_field_is_rejected_without_retrying_callback() -> None:
    bridge = AsyncioThreadBridge()
    bridge.start()
    target = _Target()
    event = _sdk_event()
    cast(Any, event).header.security_semantics = "unknown"
    try:
        OfficialFeishuMessageCallback(
            target,
            lark_module=SimpleNamespace(JSON=_Json),
            bridge=bridge,
        )(event)
    finally:
        bridge.close()
    assert target.received == 0
    assert target.rejected == 1


def test_callback_retry_and_timeout_raise_only_a_fixed_sanitized_exception() -> None:
    bridge = AsyncioThreadBridge()
    bridge.start()
    started = time.perf_counter()
    try:
        callback = OfficialFeishuMessageCallback(
            _Target(delay=0.2),
            lark_module=SimpleNamespace(JSON=_Json),
            bridge=bridge,
            callback_budget_seconds=0.02,
        )
        with pytest.raises(FeishuSdkCallbackRetry) as caught:
            callback(_sdk_event())
    finally:
        bridge.close()
    assert str(caught.value) == "FEISHU_CALLBACK_RETRY"
    assert time.perf_counter() - started < 0.15


class _HandlerBuilder:
    def __init__(self, args: tuple[object, ...]) -> None:
        self.args = args
        self.registrations: list[tuple[str, object]] = []

    def register_p2_im_message_receive_v1(self, callback: object) -> _HandlerBuilder:
        self.registrations.append(("p2.im.message.receive_v1", callback))
        return self

    def build(self) -> _HandlerBuilder:
        return self


class _Dispatcher:
    builders: ClassVar[list[_HandlerBuilder]] = []

    @classmethod
    def builder(cls, *args: object) -> _HandlerBuilder:
        builder = _HandlerBuilder(args)
        cls.builders.append(builder)
        return builder


class _WsClient:
    constructed: ClassVar[list[_WsClient]] = []

    def __init__(self, app_id: str, app_secret: str, **kwargs: object) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.kwargs = kwargs
        self.starts = 0
        self.constructed.append(self)

    def start(self) -> None:
        self.starts += 1


def _bindings() -> LarkSdkBindings:
    lark = SimpleNamespace(
        EventDispatcherHandler=_Dispatcher,
        ws=SimpleNamespace(Client=_WsClient),
        LogLevel=SimpleNamespace(ERROR="ERROR", INFO="RAW_INFO", DEBUG="RAW_DEBUG"),
        JSON=_Json,
    )
    return LarkSdkBindings(
        lark=lark,
        reply_request=object(),
        reply_body=object(),
        patch_request=object(),
        patch_body=object(),
    )


def test_builder_registers_only_p2_message_and_ws_rejects_info_and_debug() -> None:
    _Dispatcher.builders.clear()
    _WsClient.constructed.clear()
    bindings = _bindings()
    callback = object()
    handler = build_lark_event_handler(bindings, callback)
    lifecycle = build_lark_ws_client(
        bindings,
        app_id="cli_synthetic",
        app_secret="synthetic-secret-never-real",
        event_handler=handler,
    )
    assert len(_Dispatcher.builders) == 1
    assert _Dispatcher.builders[0].args == ("", "")
    assert _Dispatcher.builders[0].registrations == [("p2.im.message.receive_v1", callback)]
    assert len(_WsClient.constructed) == 1
    assert _WsClient.constructed[0].kwargs == {
        "event_handler": handler,
        "log_level": "ERROR",
        "auto_reconnect": True,
    }
    assert _WsClient.constructed[0].kwargs["log_level"] not in {"RAW_INFO", "RAW_DEBUG"}
    assert lifecycle is _WsClient.constructed[0]


class _FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


def test_process_shutdown_uses_injected_lifecycle_without_private_sdk_calls() -> None:
    engine = _FakeEngine()
    bridge = AsyncioThreadBridge()
    lifecycle = _WsClient("cli_synthetic", "synthetic-secret", event_handler=object())
    runtime = FeishuWorkerRuntime(
        enabled=True,
        bridge=bridge,
        lifecycle=lifecycle,
        engine=cast(AsyncEngine, engine),
    )
    with pytest.raises(FeishuSdkRuntimeError, match="FEISHU_WS_CLIENT_STOPPED"):
        runtime.run()
    assert lifecycle.starts == 1
    assert engine.disposed is True
    assert bridge.running is False


class _BlockingLifecycle:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def start(self) -> None:
        self.started.set()
        self.release.wait(timeout=2.0)


class _FailingOutboundWorker:
    async def run_forever(self, stop: asyncio.Event) -> None:
        del stop
        raise RuntimeError("synthetic database url must remain hidden")

    def wake(self) -> None:
        return None


def test_outbound_worker_failure_stops_ingress_process_with_sanitized_health_error() -> None:
    engine = _FakeEngine()
    bridge = AsyncioThreadBridge()
    lifecycle = _BlockingLifecycle()
    runtime = FeishuWorkerRuntime(
        enabled=True,
        bridge=bridge,
        lifecycle=lifecycle,
        outbound_worker=cast(Any, _FailingOutboundWorker()),
        engine=cast(AsyncEngine, engine),
    )
    try:
        with pytest.raises(FeishuSdkRuntimeError) as caught:
            runtime.run()
    finally:
        lifecycle.release.set()
    assert lifecycle.started.is_set()
    assert str(caught.value) == "FEISHU_OUTBOUND_WORKER_FAILED"
    assert "database" not in str(caught.value)
    assert engine.disposed is True
    assert bridge.running is False


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [
        ("FEISHU_WS_CLIENT_STOPPED", FEISHU_WORKER_EXIT_WS_STOPPED),
        ("FEISHU_WS_CLIENT_FAILED", FEISHU_WORKER_EXIT_WS_FAILED),
        ("FEISHU_OUTBOUND_WORKER_STOPPED", FEISHU_WORKER_EXIT_OUTBOUND_STOPPED),
        ("FEISHU_OUTBOUND_WORKER_FAILED", FEISHU_WORKER_EXIT_OUTBOUND_FAILED),
    ],
)
def test_worker_main_maps_runtime_health_to_fixed_process_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: str,
    exit_code: int,
) -> None:
    class Runtime:
        def run(self) -> None:
            raise FeishuSdkRuntimeError(status)

    monkeypatch.setattr(
        FeishuWorkerSettings,
        "from_environment",
        staticmethod(lambda: SimpleNamespace(enabled=True)),
    )
    monkeypatch.setattr(
        worker_main,
        "build_feishu_worker_runtime",
        lambda settings: Runtime(),
    )
    assert worker_main.main() == exit_code
    captured = capsys.readouterr()
    assert captured.out == f"{status}\n"
    assert captured.err == ""

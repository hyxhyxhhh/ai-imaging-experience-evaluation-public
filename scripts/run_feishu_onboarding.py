"""Fixed-path launcher and isolated inner process for TASK-011A onboarding."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
_EVENT_LOOP_POLICY_FAILED = "FEISHU_ONBOARDING_OPERATION_FAILED"


class _FeishuOnboardingEventLoopPolicyError(RuntimeError):
    """Fixed internal failure for entrypoint event-loop policy setup."""


def _windows_selector_policy_factory() -> asyncio.AbstractEventLoopPolicy:
    factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if not callable(factory):
        raise _FeishuOnboardingEventLoopPolicyError(_EVENT_LOOP_POLICY_FAILED)
    return cast(asyncio.AbstractEventLoopPolicy, factory())


def _install_windows_selector_event_loop_policy(
    *,
    platform_name: str | None = None,
    policy_factory: Callable[
        [], asyncio.AbstractEventLoopPolicy
    ] = _windows_selector_policy_factory,
    policy_setter: Callable[
        [asyncio.AbstractEventLoopPolicy], None
    ] = asyncio.set_event_loop_policy,
) -> None:
    if (sys.platform if platform_name is None else platform_name) != "win32":
        return
    try:
        policy_setter(policy_factory())
    except Exception:
        raise _FeishuOnboardingEventLoopPolicyError(
            _EVENT_LOOP_POLICY_FAILED
        ) from None


def _run_inner_with_event_loop_policy(
    command_value: str,
    *,
    platform_name: str | None = None,
    policy_factory: Callable[
        [], asyncio.AbstractEventLoopPolicy
    ] = _windows_selector_policy_factory,
    policy_setter: Callable[
        [asyncio.AbstractEventLoopPolicy], None
    ] = asyncio.set_event_loop_policy,
    runner: Callable[
        [Coroutine[Any, Any, tuple[int, str]]], tuple[int, str]
    ] = asyncio.run,
) -> tuple[int, str]:
    try:
        _install_windows_selector_event_loop_policy(
            platform_name=platform_name,
            policy_factory=policy_factory,
            policy_setter=policy_setter,
        )
    except _FeishuOnboardingEventLoopPolicyError:
        return 2, _EVENT_LOOP_POLICY_FAILED
    return runner(_run_inner(command_value))


async def _run_inner(command_value: str) -> tuple[int, str]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.onboarding import (
        FeishuOnboardingCommand,
        FeishuOnboardingRuntimeError,
        FeishuOnboardingSettings,
        build_capture_process,
        onboarding_status,
        prepare_discovery,
        profile_harden,
        recover_onboarding,
        supervise_discovery_capture,
    )
    from apps.feishu_worker.onboarding_finalize import FeishuOnboardingFinalizeError
    from apps.feishu_worker.onboarding_state import (
        AtomicProfileUpdater,
        FeishuOnboardingLocalError,
        OnboardingPrivateStore,
    )
    from imaging_domain.feishu_onboarding import (
        FeishuOnboardingMode,
        FeishuOnboardingTargetError,
    )

    command: FeishuOnboardingCommand | None = None
    try:
        command = FeishuOnboardingCommand(command_value)
        if command is FeishuOnboardingCommand.PROFILE_HARDEN:
            return 0, profile_harden()
        store = OnboardingPrivateStore()
        if command is FeishuOnboardingCommand.ONBOARDING_STATUS:
            return 0, onboarding_status(store)
        if command is FeishuOnboardingCommand.RECOVER:
            return 0, recover_onboarding(store, AtomicProfileUpdater())
        if command is FeishuOnboardingCommand.ONBOARDING_RECONCILE_DB_SSL:
            from apps.feishu_worker.onboarding_finalize import (
                DB_SSL_RECONCILE_IMPORT_PROBE_VARIABLE,
                FeishuOnboardingDbSslReconcileSettings,
                assert_db_ssl_reconcile_import_ready,
                reconcile_onboarding_db_ssl,
            )

            import_probe = (
                os.environ.get(DB_SSL_RECONCILE_IMPORT_PROBE_VARIABLE) == "true"
            )
            reconcile_settings = (
                FeishuOnboardingDbSslReconcileSettings.from_environment(
                    os.environ,
                    load_database=not import_probe,
                )
            )
            if not reconcile_settings.enabled:
                return 2, "FEISHU_ONBOARDING_DISABLED"
            profile_updater = AtomicProfileUpdater()
            if import_probe:
                return 0, assert_db_ssl_reconcile_import_ready(
                    reconcile_settings,
                    store=store,
                    profile_updater=profile_updater,
                )
            status = reconcile_onboarding_db_ssl(
                reconcile_settings,
                store=store,
                profile_updater=profile_updater,
            )
            return 0, status
        if command is FeishuOnboardingCommand.ONBOARDING_FINALIZE:
            from apps.feishu_worker.onboarding_finalize import (
                FINALIZE_IMPORT_PROBE_VARIABLE,
                FeishuOnboardingFinalizeSettings,
                finalize_onboarding,
            )
            from database.feishu_onboarding_repository import (
                SqlAlchemyFeishuOnboardingTargetResolver,
                create_feishu_onboarding_engine,
            )
            from database.session import create_session_factory

            import_probe = os.environ.get(FINALIZE_IMPORT_PROBE_VARIABLE) == "true"
            finalize_settings = FeishuOnboardingFinalizeSettings.from_environment(
                os.environ,
                load_database=not import_probe,
            )
            if not finalize_settings.enabled:
                return 2, "FEISHU_ONBOARDING_DISABLED"
            if import_probe:
                if finalize_settings.app_id is None:
                    return 2, "FEISHU_ONBOARDING_FINALIZE_FAILED"
                profile_updater = AtomicProfileUpdater()
                readiness = store.assert_finalize_import_ready(
                    expected_app_id=finalize_settings.app_id,
                    now=datetime.now(UTC),
                    profile_snapshot=lambda: profile_updater.snapshot_fields(
                        {"FEISHU_LIVE_MODE"}
                    ),
                )
                return 0, readiness
            _, database, _ = finalize_settings.require_enabled()
            engine = create_feishu_onboarding_engine(database.runtime_url)
            try:
                status = await finalize_onboarding(
                    finalize_settings,
                    store=store,
                    profile_updater=AtomicProfileUpdater(),
                    target_resolver=SqlAlchemyFeishuOnboardingTargetResolver(
                        create_session_factory(engine),
                        expected_runtime_role=database.runtime_role,
                    ),
                )
            finally:
                await engine.dispose()
            return (
                0
                if status
                in {
                    "FEISHU_ONBOARDING_FINALIZED",
                    "FEISHU_ONBOARDING_FINALIZE_REPLAYED",
                }
                else 2
            ), status
        mode = FeishuOnboardingMode(command.value)
        settings = FeishuOnboardingSettings.from_environment(mode, os.environ)
        if not settings.enabled:
            return 2, "FEISHU_ONBOARDING_DISABLED"
        if command is FeishuOnboardingCommand.DISCOVERY_PREPARE:
            import httpx

            from apps.feishu_worker.live_verify import HttpxFeishuBotInfoClient

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5.0),
                follow_redirects=False,
            ) as client:
                status = await prepare_discovery(
                    settings,
                    bot_info_client=HttpxFeishuBotInfoClient(client),
                    store=store,
                    profile_updater=AtomicProfileUpdater(),
                )
            return 0, status
        status = supervise_discovery_capture(
            store=store,
            process_factory=build_capture_process,
            timeout_seconds=float(settings.ttl_seconds),
        )
        return (0 if status == "FEISHU_DISCOVERY_CAPTURED" else 2), status
    except FeishuOnboardingTargetError as error:
        if str(error) in {
            "FEISHU_ONBOARDING_TARGET_MISSING",
            "FEISHU_ONBOARDING_TARGET_AMBIGUOUS",
        }:
            return 2, str(error)
        return 2, "FEISHU_ONBOARDING_FINALIZE_FAILED"
    except (
        FeishuOnboardingFinalizeError,
        FeishuOnboardingRuntimeError,
        FeishuOnboardingLocalError,
    ):
        failures = {
            FeishuOnboardingCommand.PROFILE_HARDEN: "FEISHU_PROFILE_HARDEN_FAILED",
            FeishuOnboardingCommand.DISCOVERY_PREPARE: "FEISHU_DISCOVERY_PREPARE_FAILED",
            FeishuOnboardingCommand.DISCOVERY_CAPTURE: "FEISHU_DISCOVERY_CAPTURE_FAILED",
            FeishuOnboardingCommand.ONBOARDING_FINALIZE: "FEISHU_ONBOARDING_FINALIZE_FAILED",
            FeishuOnboardingCommand.ONBOARDING_RECONCILE_DB_SSL: (
                "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
            ),
            FeishuOnboardingCommand.ONBOARDING_STATUS: "FEISHU_ONBOARDING_STATUS_FAILED",
            FeishuOnboardingCommand.RECOVER: "FEISHU_ONBOARDING_RECOVERY_FAILED",
        }
        if command is None:
            return 2, "FEISHU_ONBOARDING_OPERATION_FAILED"
        return 2, failures[command]
    except Exception:
        return 2, "FEISHU_ONBOARDING_OPERATION_FAILED"


def _run_capture_child() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.onboarding import (
        FeishuOnboardingSettings,
        run_discovery_sdk_child,
    )
    from imaging_domain.feishu_onboarding import FeishuOnboardingMode

    try:
        settings = FeishuOnboardingSettings.from_environment(
            FeishuOnboardingMode.DISCOVERY_CAPTURE,
            os.environ,
        )
        run_discovery_sdk_child(settings)
    except Exception:
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments == ["--capture-child"]:
        return _run_capture_child()
    if len(arguments) == 2 and arguments[0] == "--inner":
        exit_code, status = _run_inner_with_event_loop_policy(arguments[1])
        print(status)
        return exit_code
    if len(arguments) != 1:
        print("FEISHU_ONBOARDING_MODE_REQUIRED")
        return 2
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.onboarding import launch_onboarding

    result = launch_onboarding(arguments[0])
    print(result.status_code)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

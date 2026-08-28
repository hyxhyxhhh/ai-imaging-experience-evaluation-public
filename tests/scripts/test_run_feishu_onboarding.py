"""Offline entrypoint regressions for the TASK-011A onboarding launcher."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, cast

import pytest

from scripts import run_feishu_onboarding as launcher

type Runner = Callable[
    [Coroutine[Any, Any, tuple[int, str]]],
    tuple[int, str],
]


def _policy() -> asyncio.AbstractEventLoopPolicy:
    return cast(asyncio.AbstractEventLoopPolicy, object())


def _runner(
    events: list[str],
) -> Runner:
    def run(coroutine: Coroutine[Any, Any, tuple[int, str]]) -> tuple[int, str]:
        events.append("run")
        coroutine.close()
        return 0, "FEISHU_SYNTHETIC_OK"

    return run


@pytest.mark.parametrize(
    "command",
    ["onboarding-finalize", "onboarding-reconcile-db-ssl"],
)
def test_windows_selector_policy_is_installed_before_asyncio_run(command: str) -> None:
    events: list[str] = []
    policy = _policy()

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        return policy

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        assert candidate is policy
        events.append("set")

    assert launcher._run_inner_with_event_loop_policy(
        command,
        platform_name="win32",
        policy_factory=factory,
        policy_setter=setter,
        runner=_runner(events),
    ) == (0, "FEISHU_SYNTHETIC_OK")
    assert events == ["factory", "set", "run"]


def test_non_windows_does_not_construct_or_install_windows_policy() -> None:
    events: list[str] = []

    def forbidden_factory() -> asyncio.AbstractEventLoopPolicy:
        raise AssertionError("policy factory must not run")

    def forbidden_setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        del candidate
        raise AssertionError("policy setter must not run")

    assert launcher._run_inner_with_event_loop_policy(
        "onboarding-finalize",
        platform_name="linux",
        policy_factory=forbidden_factory,
        policy_setter=forbidden_setter,
        runner=_runner(events),
    ) == (0, "FEISHU_SYNTHETIC_OK")
    assert events == ["run"]


@pytest.mark.parametrize("failure_point", ["missing", "setter"])
def test_windows_policy_failure_is_fixed_and_never_starts_asyncio(
    failure_point: str,
) -> None:
    events: list[str] = []

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        if failure_point == "missing":
            raise AttributeError("synthetic platform capability detail")
        return _policy()

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        del candidate
        events.append("set")
        raise OSError("synthetic policy installation detail")

    assert launcher._run_inner_with_event_loop_policy(
        "onboarding-finalize",
        platform_name="win32",
        policy_factory=factory,
        policy_setter=setter,
        runner=_runner(events),
    ) == (2, "FEISHU_ONBOARDING_OPERATION_FAILED")
    assert "run" not in events


def test_inner_cli_prints_only_fixed_policy_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        launcher,
        "_run_inner_with_event_loop_policy",
        lambda command: (2, "FEISHU_ONBOARDING_OPERATION_FAILED"),
    )
    assert launcher.main(["--inner", "onboarding-finalize"]) == 2
    output = capsys.readouterr()
    assert output.out == "FEISHU_ONBOARDING_OPERATION_FAILED\n"
    assert output.err == ""

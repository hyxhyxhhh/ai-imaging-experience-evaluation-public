"""Offline entrypoint regressions for the controlled Feishu live verifier."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import pytest

from scripts import verify_feishu_live as cli


def _policy() -> asyncio.AbstractEventLoopPolicy:
    return asyncio.DefaultEventLoopPolicy()


def _runner(
    events: list[str],
) -> Callable[[Coroutine[Any, Any, tuple[int, str]]], tuple[int, str]]:
    def run(
        coroutine: Coroutine[Any, Any, tuple[int, str]],
    ) -> tuple[int, str]:
        events.append("run")
        coroutine.close()
        return 0, "FEISHU_SYNTHETIC_OK"

    return run


def test_windows_selector_policy_is_installed_before_asyncio_run() -> None:
    events: list[str] = []
    policy = _policy()

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        return policy

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        assert candidate is policy
        events.append("set")

    assert cli._run_with_event_loop_policy(
        "provision",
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

    assert cli._run_with_event_loop_policy(
        "preflight",
        platform_name="linux",
        policy_factory=forbidden_factory,
        policy_setter=forbidden_setter,
        runner=_runner(events),
    ) == (0, "FEISHU_SYNTHETIC_OK")
    assert events == ["run"]


@pytest.mark.parametrize("failure_point", ["missing", "construct", "setter"])
def test_windows_policy_failure_is_fixed_and_never_starts_async_work(
    failure_point: str,
) -> None:
    events: list[str] = []

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        if failure_point == "missing":
            raise AttributeError("synthetic missing capability detail")
        if failure_point == "construct":
            raise RuntimeError("synthetic constructor detail")
        return _policy()

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        del candidate
        events.append("set")
        raise OSError("synthetic policy setter detail")

    result = cli._run_with_event_loop_policy(
        "provision",
        platform_name="win32",
        policy_factory=factory,
        policy_setter=setter,
        runner=_runner(events),
    )
    assert result == (2, "FEISHU_LIVE_OPERATION_FAILED")
    assert "run" not in events
    assert "synthetic" not in result[1]


def test_cli_prints_only_fixed_policy_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli,
        "_run_with_event_loop_policy",
        lambda mode: (2, "FEISHU_LIVE_OPERATION_FAILED"),
    )

    assert cli.main(["provision"]) == 2
    output = capsys.readouterr()
    assert output.out == "FEISHU_LIVE_OPERATION_FAILED\n"
    assert output.err == ""

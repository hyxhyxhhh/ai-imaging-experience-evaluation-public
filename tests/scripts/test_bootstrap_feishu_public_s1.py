"""Offline CLI and event-loop tests for the fixed TASK-011B entrypoint."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast

import pytest

from database.feishu_public_s1_bootstrap import FeishuPublicS1BootstrapStatus
from scripts import bootstrap_feishu_public_s1 as cli


def _policy() -> asyncio.AbstractEventLoopPolicy:
    return cast(asyncio.AbstractEventLoopPolicy, object())


def test_windows_policy_is_installed_before_async_runner() -> None:
    events: list[str] = []
    policy = _policy()

    def factory() -> asyncio.AbstractEventLoopPolicy:
        events.append("factory")
        return policy

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        assert candidate is policy
        events.append("set")

    cli._install_windows_selector_policy(
        platform_name="win32",
        policy_factory=factory,
        policy_setter=setter,
    )
    events.append("run")
    assert events == ["factory", "set", "run"]


def test_main_installs_policy_before_creating_async_work(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[str] = []

    def install() -> None:
        events.append("install")

    async def run() -> str:
        events.append("run")
        return "FEISHU_PUBLIC_S1_REPLAYED"

    monkeypatch.setattr(cli, "_install_windows_selector_policy", install)
    monkeypatch.setattr(cli, "_run", run)
    assert cli.main([]) == 0
    assert events == ["install", "run"]
    assert capsys.readouterr().out == "FEISHU_PUBLIC_S1_REPLAYED\n"


def test_non_windows_never_constructs_or_sets_windows_policy() -> None:
    def forbidden_factory() -> asyncio.AbstractEventLoopPolicy:
        raise AssertionError("policy factory must not run")

    def forbidden_setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        del candidate
        raise AssertionError("policy setter must not run")

    cli._install_windows_selector_policy(
        platform_name="linux",
        policy_factory=forbidden_factory,
        policy_setter=forbidden_setter,
    )


@pytest.mark.parametrize("failure_point", ["missing", "setter"])
def test_windows_policy_failure_is_fixed_and_redacted(failure_point: str) -> None:
    def factory() -> asyncio.AbstractEventLoopPolicy:
        if failure_point == "missing":
            raise AttributeError("synthetic capability detail")
        return _policy()

    def setter(candidate: asyncio.AbstractEventLoopPolicy) -> None:
        del candidate
        raise OSError("synthetic setup detail")

    with pytest.raises(RuntimeError, match=r"^FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED$"):
        cli._install_windows_selector_policy(
            platform_name="win32",
            policy_factory=factory,
            policy_setter=setter,
        )


@pytest.mark.asyncio
async def test_run_uses_only_fixed_task003_loader_and_migration_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[object] = []
    target = object()
    monkeypatch.setenv("DB_URL", "ambient-synthetic-poison")
    monkeypatch.setenv("TEST_DATABASE_URL", "ambient-synthetic-poison")

    class _Engine:
        async def dispose(self) -> None:
            events.append("dispose")

    def load() -> object:
        events.append("load")
        return SimpleNamespace(target=target)

    def engine_factory(candidate: object) -> _Engine:
        assert candidate is target
        events.append("engine")
        return _Engine()

    def session_factory(engine: _Engine) -> object:
        events.append(engine)
        return "synthetic-session-factory"

    async def bootstrap(candidate: object) -> FeishuPublicS1BootstrapStatus:
        assert candidate == "synthetic-session-factory"
        events.append("bootstrap")
        return FeishuPublicS1BootstrapStatus.BOOTSTRAPPED

    monkeypatch.setattr(cli, "load_task003_allowed_environment", load)
    monkeypatch.setattr(cli, "create_feishu_public_s1_bootstrap_engine", engine_factory)
    monkeypatch.setattr(cli, "create_session_factory", session_factory)
    monkeypatch.setattr(cli, "bootstrap_feishu_public_s1", bootstrap)
    assert await cli._run() == "FEISHU_PUBLIC_S1_BOOTSTRAPPED"
    assert events[0:2] == ["load", "engine"]
    assert isinstance(events[2], _Engine)
    assert events[3:] == ["bootstrap", "dispose"]


@pytest.mark.parametrize("arguments", [["unexpected"], ["--profile", "synthetic"]])
def test_cli_rejects_all_arguments_without_policy_or_async_work(
    arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli,
        "_install_windows_selector_policy",
        lambda: (_ for _ in ()).throw(AssertionError("policy must not run")),
    )
    assert cli.main(arguments) == 2
    output = capsys.readouterr()
    assert output.out == "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED\n"
    assert output.err == ""


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [
        ("FEISHU_PUBLIC_S1_BOOTSTRAPPED", 0),
        ("FEISHU_PUBLIC_S1_REPLAYED", 0),
        ("FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED", 2),
    ],
)
def test_cli_outputs_one_fixed_code_only(
    status: str,
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def run() -> str:
        return status

    monkeypatch.setattr(cli, "_install_windows_selector_policy", lambda: None)
    monkeypatch.setattr(cli, "_run", run)
    assert cli.main([]) == exit_code
    output = capsys.readouterr()
    assert output.out == f"{status}\n"
    assert output.err == ""


def test_cli_maps_loader_or_async_failure_without_exception_text(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fail() -> str:
        raise RuntimeError("synthetic DSN and role detail")

    monkeypatch.setattr(cli, "_install_windows_selector_policy", lambda: None)
    monkeypatch.setattr(cli, "_run", fail)
    assert cli.main([]) == 2
    output = capsys.readouterr()
    assert output.out == "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED\n"
    assert output.err == ""

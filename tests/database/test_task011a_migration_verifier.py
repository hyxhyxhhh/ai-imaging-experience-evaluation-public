"""Offline fail-closed proofs for the TASK-011A migration entry point."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import psycopg
import pytest
from alembic import command as alembic_command
from alembic.config import Config

import scripts.verify_task011a_migrations as verifier
from database.migration_status import HEAD_REVISION
from scripts.verify_task011a_migrations import (
    Task011aMigrationVerificationError,
    _configure_alembic,
    _validated_target,
    main,
)


def _environment(
    *,
    host: str = "127.0.0.1",
    database: str = "imaging_business_test",
    suffix: str = "",
) -> dict[str, str]:
    return {
        "TEST_DATABASE_MIGRATION_URL": (
            f"postgresql+psycopg://synthetic:synthetic@{host}/{database}{suffix}"
        ),
        "TEST_DATABASE_RUNTIME_ROLE": "synthetic_runtime",
    }


def test_default_and_missing_profile_fail_closed(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([], {}) == 2
    assert capsys.readouterr().out.strip() == "TASK011A_MIGRATION_MODE_ALLOWED=false"
    assert main(["check"], {}) == 2
    assert capsys.readouterr().out.strip() == "TASK011A_POSTGRES_TARGET_SAFE=false"


@pytest.mark.parametrize(
    ("host", "database"),
    [
        ("localhost", "imaging_business_test"),
        ("127.0.0.1", "imaging_business_dev"),
    ],
)
def test_non_test_targets_are_rejected(host: str, database: str) -> None:
    with pytest.raises(
        Task011aMigrationVerificationError,
        match="TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED",
    ):
        _validated_target(_environment(host=host, database=database))


@pytest.mark.parametrize(
    "suffix",
    [
        "?host=192.0.2.1",
        "?hostaddr=192.0.2.1",
        "?dbname=imaging_business_dev",
        "?port=6543",
        "?options=-csearch_path%3Dpublic",
        "?service=unsafe",
        "?sslmode=require&sslmode=verify-full",
        "?sslmode=",
        "?sslmode=unknown",
        "?sslmode=allow",
        "#connection-override",
    ],
)
def test_unsafe_query_and_fragment_connection_overrides_are_rejected(
    suffix: str,
) -> None:
    with pytest.raises(
        Task011aMigrationVerificationError,
        match="TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED",
    ):
        _validated_target(_environment(suffix=suffix))


@pytest.mark.parametrize(
    "sslmode",
    ["disable", "prefer", "require", "verify-ca", "verify-full"],
)
def test_single_runtime_supported_sslmode_is_allowed(sslmode: str) -> None:
    target = _validated_target(_environment(suffix=f"?sslmode={sslmode}"))

    assert repr(target).count("[REDACTED]") == 2


def test_valid_target_repr_never_exposes_connection_or_role() -> None:
    target = _validated_target(_environment())
    rendered = repr(target)
    assert "synthetic" not in rendered
    assert "127.0.0.1" not in rendered
    assert "imaging_business_test" not in rendered
    assert rendered.count("[REDACTED]") == 2


def test_validated_test_variables_are_explicitly_mapped_for_alembic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = _environment()
    target = _validated_target(environment)
    monkeypatch.delenv("DB_MIGRATION_URL", raising=False)
    monkeypatch.delenv("DB_RUNTIME_ROLE", raising=False)

    _configure_alembic(target)

    assert os.environ["DB_MIGRATION_URL"] == environment["TEST_DATABASE_MIGRATION_URL"]
    assert os.environ["DB_RUNTIME_ROLE"] == environment["TEST_DATABASE_RUNTIME_ROLE"]


def test_actual_database_address_must_be_ipv4_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.return_value.fetchone.return_value = (
        "imaging_business_test",
        "192.0.2.8",
    )
    connect = MagicMock(return_value=connection)
    monkeypatch.setattr(psycopg, "connect", connect)

    with pytest.raises(Task011aMigrationVerificationError) as caught:
        verifier._read_revision_and_verify_database(
            _validated_target(_environment())
        )

    assert str(caught.value) == "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
    assert connect.call_count == 1


def test_host_function_pure_loopback_result_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint_result = MagicMock()
    endpoint_result.fetchone.return_value = ("imaging_business_test", "127.0.0.1")
    revision_result = MagicMock()
    revision_result.fetchone.return_value = (HEAD_REVISION,)
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.side_effect = [endpoint_result, revision_result]
    monkeypatch.setattr(psycopg, "connect", MagicMock(return_value=connection))

    revision = verifier._read_revision_and_verify_database(
        _validated_target(_environment())
    )

    assert revision == HEAD_REVISION
    assert connection.execute.call_args_list[0].args == (
        "SELECT current_database(), host(inet_server_addr())",
    )


def test_masked_loopback_result_is_rejected_after_host_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.return_value.fetchone.return_value = (
        "imaging_business_test",
        "127.0.0.1/32",
    )
    monkeypatch.setattr(psycopg, "connect", MagicMock(return_value=connection))

    with pytest.raises(
        Task011aMigrationVerificationError,
        match="TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED",
    ):
        verifier._read_revision_and_verify_database(
            _validated_target(_environment())
        )


def test_partial_downgrade_failure_attempts_head_recovery_and_stays_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[tuple[str, str]] = []

    def upgrade(_config: Config, revision: str) -> None:
        actions.append(("upgrade", revision))

    def downgrade(_config: Config, revision: str) -> None:
        actions.append(("downgrade", revision))
        raise RuntimeError("synthetic partial downgrade")

    monkeypatch.setattr(alembic_command, "upgrade", upgrade)
    monkeypatch.setattr(alembic_command, "downgrade", downgrade)
    monkeypatch.setattr(verifier, "_check", lambda _config: None)

    assert verifier._roundtrip(Config(), _validated_target(_environment())) is False
    assert actions == [
        ("upgrade", "head"),
        ("downgrade", verifier.ROUNDTRIP_TARGET),
        ("upgrade", "head"),
    ]


def test_post_downgrade_false_path_attempts_head_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[tuple[str, str]] = []

    def upgrade(_config: Config, revision: str) -> None:
        actions.append(("upgrade", revision))

    def downgrade(_config: Config, revision: str) -> None:
        actions.append(("downgrade", revision))

    monkeypatch.setattr(alembic_command, "upgrade", upgrade)
    monkeypatch.setattr(alembic_command, "downgrade", downgrade)
    monkeypatch.setattr(verifier, "_check", lambda _config: None)
    monkeypatch.setattr(
        verifier,
        "_read_revision_and_verify_database",
        lambda _target: "unexpected_revision",
    )

    assert verifier._roundtrip(Config(), _validated_target(_environment())) is False
    assert actions == [
        ("upgrade", "head"),
        ("downgrade", verifier.ROUNDTRIP_TARGET),
        ("upgrade", "head"),
    ]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (
            "check",
            [
                "TASK011A_POSTGRES_TARGET_SAFE=true",
                f"TASK011A_POSTGRES_INITIAL_REVISION={HEAD_REVISION}",
                "TASK011A_ALEMBIC_CHECK=true",
                f"TASK011A_POSTGRES_FINAL_REVISION={HEAD_REVISION}",
            ],
        ),
        (
            "roundtrip",
            [
                "TASK011A_POSTGRES_TARGET_SAFE=true",
                f"TASK011A_POSTGRES_INITIAL_REVISION={HEAD_REVISION}",
                f"TASK011A_POSTGRES_FINAL_REVISION={HEAD_REVISION}",
                "TASK011A_MIGRATION_ROUNDTRIP=true",
            ],
        ),
    ],
)
def test_success_output_contract_remains_fixed_and_redacted(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    expected: list[str],
) -> None:
    monkeypatch.setattr(
        verifier,
        "_read_revision_and_verify_database",
        lambda _target: HEAD_REVISION,
    )
    monkeypatch.setattr(verifier, "_configure_alembic", lambda _target: Config())
    monkeypatch.setattr(verifier, "_check", lambda _config: None)
    monkeypatch.setattr(verifier, "_roundtrip", lambda _config, _target: True)

    assert main([mode], _environment()) == 0
    assert capsys.readouterr().out.strip().splitlines() == expected

"""Offline structural proof for TASK-011A public-audience migration 0010."""

import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from sqlalchemy import Column

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "migrations" / "versions" / "0010_task011a_public_s1_audience.py"


class _FinalName(str):
    """Marker proving the migration opted out of naming-convention expansion."""


class _Operations:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        def record(*args: object, **kwargs: object) -> None:
            self.calls.append((name, args, kwargs))

        return record

    def f(self, name: str) -> _FinalName:
        self.calls.append(("f", (name,), {}))
        return _FinalName(name)


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("task011a_migration_0010", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _calls(operations: _Operations, name: str) -> list[tuple[object, ...]]:
    return [args for operation, args, _kwargs in operations.calls if operation == name]


def _check_names(operations: _Operations, operation_name: str) -> list[object]:
    return [
        args[0]
        for operation, args, kwargs in operations.calls
        if operation == operation_name
        and (
            operation_name == "create_check_constraint"
            or kwargs.get("type_") == "check"
        )
    ]


def test_migration_is_linear_and_existing_apps_default_to_mapped_only() -> None:
    module = _module()
    assert module.revision == "0010_task011a_public_s1_audience"
    assert module.down_revision == "0009_task011a_delivery_app_idx"

    operations = _Operations()
    module.__dict__["op"] = operations
    module.upgrade()

    added = _calls(operations, "add_column")
    audience = next(
        cast_column(args[1])
        for args in added
        if args[0] == "feishu_app_bindings" and cast_column(args[1]).name == "audience_mode"
    )
    assert audience.nullable is False
    assert str(audience.server_default.arg) == "mapped_only"  # type: ignore[union-attr]
    created_checks = _check_names(operations, "create_check_constraint")
    dropped_checks = _check_names(operations, "drop_constraint")
    assert all(isinstance(name, _FinalName) for name in created_checks + dropped_checks)
    assert {str(name) for name in created_checks} == {
        "ck_feishu_app_bindings_audience_mode_allowed",
        "ck_feishu_app_bindings_audience_binding_valid",
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_ingress_events_principal_source_allowed",
        "ck_feishu_ingress_events_state_binding_valid",
    }
    assert [str(name) for name in dropped_checks] == [
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_ingress_events_state_binding_valid",
    ]
    assert {args[0] for args in _calls(operations, "create_foreign_key")} == {
        "fk_feishu_app_public_tenant_user",
        "fk_feishu_app_public_tenant_scope",
    }
    assert {args[0] for args in _calls(operations, "create_index")} == {
        "ix_feishu_app_bindings_public_user",
        "ix_feishu_app_bindings_public_scope",
    }
    sql = "\n".join(str(args[0]) for args in _calls(operations, "execute"))
    assert "WHERE status = 'command_submitted'" in sql
    assert "principal_source = 'explicit_identity'" in sql
    assert "GRANT " not in sql.upper()


def test_upgrade_and_downgrade_cover_all_new_columns_without_grant_changes() -> None:
    module = _module()
    operations = _Operations()
    module.__dict__["op"] = operations
    module.upgrade()
    module.downgrade()

    created_checks = _check_names(operations, "create_check_constraint")
    dropped_checks = _check_names(operations, "drop_constraint")
    assert all(isinstance(name, _FinalName) for name in created_checks + dropped_checks)
    assert [str(name) for name in created_checks] == [
        "ck_feishu_app_bindings_audience_mode_allowed",
        "ck_feishu_app_bindings_audience_binding_valid",
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_ingress_events_principal_source_allowed",
        "ck_feishu_ingress_events_state_binding_valid",
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_ingress_events_state_binding_valid",
    ]
    assert [str(name) for name in dropped_checks] == [
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_ingress_events_state_binding_valid",
        "ck_feishu_ingress_events_state_binding_valid",
        "ck_feishu_ingress_events_principal_source_allowed",
        "ck_feishu_ingress_events_decision_allowed",
        "ck_feishu_app_bindings_audience_binding_valid",
        "ck_feishu_app_bindings_audience_mode_allowed",
    ]

    added = {
        (str(args[0]), cast_column(args[1]).name)
        for args in _calls(operations, "add_column")
    }
    dropped = {
        (str(args[0]), str(args[1]))
        for args in _calls(operations, "drop_column")
    }
    expected = {
        ("feishu_app_bindings", "audience_mode"),
        ("feishu_app_bindings", "public_user_id"),
        ("feishu_app_bindings", "public_permission_scope_id"),
        ("feishu_ingress_events", "principal_source"),
    }
    assert added == dropped == expected
    all_sql = "\n".join(str(args[0]) for args in _calls(operations, "execute"))
    assert "SET decision_code = 'unknown_identity'" in all_sql
    assert "WHERE decision_code = 'identity_not_authorized'" in all_sql
    assert "GRANT " not in all_sql.upper()
    assert "REVOKE " not in all_sql.upper()


def cast_column(value: object) -> Column[Any]:
    assert isinstance(value, Column)
    return value

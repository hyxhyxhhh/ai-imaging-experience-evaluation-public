"""Run the TASK-011A no-HTTP formal dispatcher companion."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from sqlalchemy import and_, or_, select, text

ROOT = Path(__file__).resolve().parents[1]


async def _run() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.api.formal_config import FormalApiSettings
    from apps.api.formal_runtime import FormalRuntime
    from database.models import (
        FeishuAppBindingRow,
        PermissionScopeRow,
        TenantRow,
        UserRow,
    )
    from database.session import create_database_engine, create_session_factory
    from database.task011a_target import (
        validate_task011a_connected_target,
        validate_task011a_database_url,
        validate_task011a_runtime_role,
    )

    settings = FormalApiSettings.from_environment()
    if (
        not settings.configured
        or settings.database is None
        or not settings.dify_formal_enabled
    ):
        return 2
    try:
        validate_task011a_database_url(settings.database.url)
    except ValueError:
        return 2
    engine = create_database_engine(settings.database)
    try:
        session_factory = create_session_factory(engine)
        now = datetime.now(UTC)
        async with session_factory() as session:
            database_name, server_address, database_role = (
                await session.execute(
                    text(
                        "SELECT current_database(), host(inet_server_addr()), "
                        "current_user"
                    )
                )
            ).one()
            validate_task011a_connected_target(database_name, server_address)
            expected_role = validate_task011a_runtime_role(
                os.environ.get("DB_RUNTIME_ROLE", "")
            )
            if database_role != expected_role:
                return 2
            rows = (
                await session.execute(
                    select(
                        FeishuAppBindingRow,
                        TenantRow,
                        UserRow,
                        PermissionScopeRow,
                    )
                    .join(TenantRow, TenantRow.id == FeishuAppBindingRow.tenant_id)
                    .join(
                        UserRow,
                        and_(
                            UserRow.tenant_id == FeishuAppBindingRow.tenant_id,
                            UserRow.id == FeishuAppBindingRow.public_user_id,
                        ),
                    )
                    .join(
                        PermissionScopeRow,
                        and_(
                            PermissionScopeRow.tenant_id
                            == FeishuAppBindingRow.tenant_id,
                            PermissionScopeRow.id
                            == FeishuAppBindingRow.public_permission_scope_id,
                        ),
                    )
                    .where(
                        FeishuAppBindingRow.status == "active",
                        FeishuAppBindingRow.audience_mode == "tenant_s1_public",
                        TenantRow.status == "active",
                        UserRow.status == "active",
                        PermissionScopeRow.status == "active",
                        PermissionScopeRow.classification_clearance == "S1",
                        PermissionScopeRow.valid_from <= now,
                        or_(
                            PermissionScopeRow.valid_to.is_(None),
                            PermissionScopeRow.valid_to > now,
                        ),
                    )
                )
            ).all()
        if len(rows) != 1:
            return 2
        _, tenant, user, scope = rows[0]
        runtime = FormalRuntime(
            settings=replace(
                settings,
                tenant_key=tenant.tenant_key,
                user_key=user.user_key,
                scoring_enabled=False,
                dispatcher_enabled=True,
            ),
            engine=engine,
        )
        principal = await runtime.resolve_principal()
        if (
            principal.tenant_id != tenant.id
            or principal.user_id != user.id
            or scope.id not in principal.allowed_scope_ids
            or not any(
                item.id == scope.id and item.classification_clearance == "S1"
                for item in principal.scopes
            )
        ):
            return 2
        await runtime.build_dispatcher(
            worker_id="feishu-live-e2e-formal-dispatcher"
        ).run_forever()
        return 0
    except BaseException:
        return 2
    finally:
        with suppress(BaseException):
            await asyncio.wait_for(engine.dispose(), timeout=2.0)


def _install_windows_selector_policy() -> bool:
    if sys.platform != "win32":
        return True
    try:
        factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
        if not callable(factory):
            return False
        policy = cast(asyncio.AbstractEventLoopPolicy, factory())
        asyncio.set_event_loop_policy(policy)
        return True
    except BaseException:
        return False


def main() -> int:
    if not _install_windows_selector_policy():
        return 2
    try:
        return asyncio.run(_run())
    except BaseException:
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

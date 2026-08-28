"""Offline proof for the authoritative Feishu S1 grant-chain evaluator."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import pytest

from database.feishu_authorization import (
    FeishuAuthorizationGrantFact,
    authorize_s1_grant_facts,
)
from imaging_domain.formal_persistence import TrustedPrincipalRecord

NOW = datetime(2026, 8, 12, 12, 0, tzinfo=UTC)
TENANT_ID = UUID("41000000-0000-4000-8000-000000000001")
USER_ID = UUID("41000000-0000-4000-8000-000000000002")
SCOPE_ID = UUID("41000000-0000-4000-8000-000000000003")


def _fact(**changes: object) -> FeishuAuthorizationGrantFact:
    fact = FeishuAuthorizationGrantFact(
        tenant_status="active",
        user_id=USER_ID,
        user_status="active",
        display_name="Synthetic Authorized User",
        scope_id=SCOPE_ID,
        scope_name="Synthetic Public S1",
        scope_status="active",
        scope_classification="S1",
        scope_valid_from=NOW - timedelta(days=1),
        scope_valid_to=NOW + timedelta(days=1),
        user_role_status="active",
        user_role_valid_from=NOW - timedelta(hours=1),
        user_role_valid_to=NOW + timedelta(hours=1),
        role_status="active",
        role_code="viewer",
    )
    return replace(fact, **cast(Any, changes))


def _authorize(
    facts: list[FeishuAuthorizationGrantFact],
) -> TrustedPrincipalRecord | None:
    return authorize_s1_grant_facts(
        facts,
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        now=NOW,
    )


def test_current_grants_return_actual_sorted_unique_role_codes() -> None:
    principal = _authorize(
        [
            _fact(role_code="viewer"),
            _fact(role_code="analyst"),
            _fact(role_code="viewer"),
        ]
    )
    assert principal is not None
    assert principal.roles == ("analyst", "viewer")
    assert principal.tenant_id == TENANT_ID
    assert principal.user_id == USER_ID
    assert principal.scopes[0].id == SCOPE_ID
    assert principal.scopes[0].classification_clearance == "S1"


@pytest.mark.parametrize(
    "facts",
    [
        [],
        [_fact(tenant_status="disabled")],
        [_fact(user_status="disabled")],
        [_fact(scope_status="disabled")],
        [_fact(scope_classification="S2")],
        [_fact(scope_valid_from=NOW + timedelta(seconds=1))],
        [_fact(scope_valid_to=NOW)],
        [_fact(user_role_status="revoked")],
        [_fact(user_role_valid_from=NOW + timedelta(seconds=1))],
        [_fact(user_role_valid_to=NOW)],
        [_fact(role_status="disabled")],
        [_fact(role_code=None)],
    ],
    ids=(
        "zero-grants",
        "tenant-disabled",
        "user-disabled",
        "scope-disabled",
        "clearance-not-s1",
        "scope-not-yet-valid",
        "scope-expired",
        "grant-revoked",
        "grant-not-yet-valid",
        "grant-expired",
        "role-disabled",
        "role-missing",
    ),
)
def test_any_missing_or_invalid_authoritative_chain_fails_closed(
    facts: list[FeishuAuthorizationGrantFact],
) -> None:
    assert _authorize(facts) is None


def test_invalid_grants_do_not_hide_a_distinct_current_role() -> None:
    principal = _authorize(
        [
            _fact(role_code="expired", user_role_valid_to=NOW),
            _fact(role_code="active"),
            _fact(role_code="disabled", role_status="disabled"),
        ]
    )
    assert principal is not None
    assert principal.roles == ("active",)

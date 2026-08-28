from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from contracts.formal_api import LocalAssistantOutput
from contracts.orchestration import ControlledPageContext
from imaging_domain.errors import DomainError
from imaging_domain.formal_failure import is_fixed_formal_error_code
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord
from imaging_domain.formal_service import (
    FormalGatewayRequestContext,
    _DifyDispatchOutcomeUnknown,
    _generate_with_dispatch_fence,
    _provider_conversation_for_gateway,
    _safe_failure_code,
    _unexpected_terminal_failure_code,
)
from imaging_domain.intelligent_answering import ModelOutputRejected
from imaging_domain.persistence import RepositoryError


class _FailingGateway:
    def __init__(self, failure: BaseException) -> None:
        self.failure = failure
        self.calls = 0

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del question, page_context, request_context
        self.calls += 1
        raise self.failure


class _HangingGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del question, page_context, request_context
        self.calls += 1
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


class _ProviderConversationRepository:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID, UUID, UUID]] = []

    async def latest_provider_conversation(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
    ) -> str:
        self.calls.append((tenant_id, owner_user_id, conversation_id))
        return f"provider-conversation-{len(self.calls)}"


class _MemoryDisabledGateway(_FailingGateway):
    reuse_provider_conversation = False


def _request_context() -> FormalGatewayRequestContext:
    return FormalGatewayRequestContext(
        trace_id="synthetic-trace",
        turn_ref="turn-synthetic",
        provider_user=f"dify-user-{'a' * 32}",
        provider_conversation_id=None,
    )


@pytest.mark.asyncio
async def test_legacy_gateway_reuses_latest_provider_conversation_by_default() -> None:
    gateway = _FailingGateway(RuntimeError("not invoked"))
    repository = _ProviderConversationRepository()
    tenant_id = UUID("10000000-0000-4000-8000-000000000001")
    user_id = UUID("10000000-0000-4000-8000-000000000002")
    conversation_id = UUID("10000000-0000-4000-8000-000000000003")

    first = await _provider_conversation_for_gateway(
        gateway,
        repository,
        tenant_id=tenant_id,
        owner_user_id=user_id,
        conversation_id=conversation_id,
    )
    second = await _provider_conversation_for_gateway(
        gateway,
        repository,
        tenant_id=tenant_id,
        owner_user_id=user_id,
        conversation_id=conversation_id,
    )

    assert (first, second) == ("provider-conversation-1", "provider-conversation-2")
    assert repository.calls == [
        (tenant_id, user_id, conversation_id),
        (tenant_id, user_id, conversation_id),
    ]


@pytest.mark.asyncio
async def test_memory_disabled_gateway_never_reads_or_reuses_provider_conversation() -> None:
    repository = _ProviderConversationRepository()
    tenant_id = UUID("20000000-0000-4000-8000-000000000001")
    user_id = UUID("20000000-0000-4000-8000-000000000002")
    conversation_id = UUID("20000000-0000-4000-8000-000000000003")

    for _ in range(2):
        assert (
            await _provider_conversation_for_gateway(
                _MemoryDisabledGateway(RuntimeError("not invoked")),
                repository,
                tenant_id=tenant_id,
                owner_user_id=user_id,
                conversation_id=conversation_id,
            )
            is None
        )

    assert repository.calls == []


def test_gateway_context_authority_is_derived_only_from_server_principal() -> None:
    tenant_id = UUID("30000000-0000-4000-8000-000000000001")
    user_id = UUID("30000000-0000-4000-8000-000000000002")
    conversation_id = UUID("30000000-0000-4000-8000-000000000003")
    scope_id = UUID("30000000-0000-4000-8000-000000000004")
    other_scope_id = UUID("30000000-0000-4000-8000-000000000005")
    untrusted_id = UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
    principal = TrustedPrincipalRecord(
        tenant_id=tenant_id,
        user_id=user_id,
        display_name="Synthetic Principal",
        roles=("viewer",),
        scopes=(
            PrincipalScopeRecord(
                id=scope_id,
                name="Synthetic Scope",
                classification_clearance="S1",
            ),
            PrincipalScopeRecord(
                id=other_scope_id,
                name="Other higher-clearance scope",
                classification_clearance="S4",
            ),
        ),
    )

    context = FormalGatewayRequestContext.from_trusted_principal(
        trace_id="synthetic-trace",
        turn_ref="turn-synthetic",
        provider_user=f"dify-user-{untrusted_id.hex}",
        provider_conversation_id=None,
        principal=principal,
        conversation_id=conversation_id,
        conversation_scope_id=scope_id,
        classification="S1",
    )

    assert context.tenant_id == tenant_id
    assert context.user_id == user_id
    assert context.conversation_id == conversation_id
    assert context.allowed_scope_ids == frozenset({scope_id})
    assert context.classification == "S1"
    assert other_scope_id not in context.allowed_scope_ids
    assert untrusted_id not in {
        context.tenant_id,
        context.user_id,
        context.conversation_id,
        *context.allowed_scope_ids,
    }

    with pytest.raises(RepositoryError, match="Conversation authority is invalid"):
        FormalGatewayRequestContext.from_trusted_principal(
            trace_id="synthetic-trace",
            turn_ref="turn-synthetic",
            provider_user="synthetic-provider-user",
            provider_conversation_id=None,
            principal=principal,
            conversation_id=conversation_id,
            conversation_scope_id=scope_id,
            classification="S2",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["DIFY_NETWORK_ERROR", "DIFY_STREAM_INCOMPLETE"])
async def test_ambiguous_dify_failure_is_fenced_without_second_post(code: str) -> None:
    gateway = _FailingGateway(
        DomainError(
            code=code,
            message="raw provider failure must not persist",
            status_code=502,
        )
    )
    with pytest.raises(_DifyDispatchOutcomeUnknown):
        await _generate_with_dispatch_fence(
            gateway,
            question="synthetic",
            page_context=None,
            request_context=_request_context(),
            timeout_seconds=1.0,
        )
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_dify_timeout_is_fenced_without_second_post() -> None:
    gateway = _HangingGateway()
    with pytest.raises(_DifyDispatchOutcomeUnknown):
        await _generate_with_dispatch_fence(
            gateway,
            question="synthetic",
            page_context=None,
            request_context=_request_context(),
            timeout_seconds=0.001,
        )
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_post_response_model_binding_rejection_is_terminal_not_ambiguous() -> None:
    gateway = _FailingGateway(ModelOutputRejected())

    with pytest.raises(ModelOutputRejected) as caught:
        await _generate_with_dispatch_fence(
            gateway,
            question="synthetic",
            page_context=None,
            request_context=_request_context(),
            timeout_seconds=1.0,
        )

    assert _safe_failure_code(caught.value) == "ADVISOR_MODEL_OUTPUT_REJECTED"
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_terminal_domain_error_persists_only_fixed_safe_code() -> None:
    failure = DomainError(
        code="DIFY_CITATION_REQUIRED",
        message="raw answer and secret must not persist",
        status_code=502,
        details={"raw": "synthetic private response"},
    )
    gateway = _FailingGateway(failure)
    with pytest.raises(DomainError) as caught:
        await _generate_with_dispatch_fence(
            gateway,
            question="synthetic",
            page_context=None,
            request_context=_request_context(),
            timeout_seconds=1.0,
        )
    assert _safe_failure_code(caught.value) == "DIFY_CITATION_REQUIRED"
    assert gateway.calls == 1


@pytest.mark.parametrize(
    "code",
    [
        "DIFY_FORMAL_ANSWER_JSON_INVALID",
        "DIFY_FORMAL_ASSISTANT_PAYLOAD_MISSING",
        "DIFY_FORMAL_ENVELOPE_SHAPE_INVALID",
        "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
        "DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
        "DIFY_FORMAL_TASK_ID_MISSING",
        "DIFY_FORMAL_WORKFLOW_DATA_INVALID",
        "DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE",
        "DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID",
    ],
)
def test_formal_stream_diagnostic_codes_are_finite_terminal_codes(code: str) -> None:
    failure = DomainError(code=code, message="private provider details", status_code=502)
    assert is_fixed_formal_error_code(code)
    assert _safe_failure_code(failure) == code


@pytest.mark.parametrize(
    "unsafe_code",
    [
        "dify_bad",
        "DIFY-BAD",
        "DIFY_" + "X" * 60,
        "PROVIDER_APP_SECRET_ABC123",
        "DIFY_TOKEN_ABC123",
        "DIFY_UNKNOWN_UPPERCASE_CODE",
    ],
)
def test_domain_error_code_allowlist_fails_closed(unsafe_code: str) -> None:
    failure = DomainError(
        code=unsafe_code,
        message="raw answer and secret must not persist",
        status_code=502,
    )
    assert _safe_failure_code(failure) == "COMMAND_PROCESSING_FAILED"
    assert _safe_failure_code(failure, gateway_response_received=True) == "OUTPUT_PROCESSING_FAILED"
    assert not is_fixed_formal_error_code(unsafe_code)


def test_repository_and_unexpected_failures_persist_only_fixed_phase_codes() -> None:
    assert (
        _safe_failure_code(RepositoryError("unsafe-code\nraw", "raw private value"))
        == "COMMAND_PROCESSING_FAILED"
    )
    assert _unexpected_terminal_failure_code(False) == "COMMAND_PROCESSING_FAILED"
    assert _unexpected_terminal_failure_code(True) == "OUTPUT_PROCESSING_FAILED"


def test_only_explicit_repository_codes_survive_the_terminal_boundary() -> None:
    assert (
        _safe_failure_code(RepositoryError("DIFY_TURN_QUERY_FAILED", "safe"))
        == "DIFY_TURN_QUERY_FAILED"
    )
    unknown = RepositoryError("UNKNOWN_UPPERCASE_CODE", "private value")
    assert _safe_failure_code(unknown) == "COMMAND_PROCESSING_FAILED"
    assert _safe_failure_code(unknown, gateway_response_received=True) == "OUTPUT_PROCESSING_FAILED"

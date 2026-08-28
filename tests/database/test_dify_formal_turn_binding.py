"""Real PostgreSQL proof for current-turn deterministic result binding."""

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from contracts.business import BusinessCapability, BusinessResultStatus
from contracts.domain_v1.conversation import (
    AssistantAnswerContentV1,
    FormalKnowledgeCitationV1,
    ProviderTraceV1,
)
from contracts.formal_api import LocalAssistantOutput
from contracts.orchestration import (
    AssistantPayload,
    AssistantPayloadStatus,
    ContextUpdates,
    ControlledPageContext,
    QueryIntent,
    QueryPlan,
    RunReference,
    SubjectMention,
    SubjectRole,
    UiView,
)
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    DifyOrchestrationTurnRow,
    JobRow,
    OutboxEventRow,
)
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.business import BusinessCapabilityGateway
from imaging_domain.errors import DomainError
from imaging_domain.formal_persistence import DifyTurnRecord
from imaging_domain.formal_service import FormalGatewayRequestContext
from imaging_domain.identity import derive_provider_user
from imaging_domain.persistence import EntityNotFoundError

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]
CONVERSATION_REF = f"dify-user-{'a' * 32}"


def _score_query_plan() -> QueryPlan:
    return QueryPlan(
        schema_version="query-plan.v1",
        intent=QueryIntent.SCORE_OVERVIEW,
        run_ref=None,
        subjects=[SubjectMention(raw_mention="CN5C", role=SubjectRole.SUBJECT)],
        scope={
            "phases": [],
            "loadStates": [],
            "kepMentions": [],
            "keiMentions": [],
            "metricMentions": [],
        },
        filters={
            "scoreMin": None,
            "scoreMax": None,
            "topN": 10,
            "sortBy": "score",
            "sortOrder": "desc",
        },
        presentation={
            "view": UiView.SCORE_OVERVIEW,
            "detailLevel": "normal",
            "includeExplanation": True,
            "includeEvidence": True,
        },
        ambiguities=[],
        missing_fields=[],
    )


def _run_status_query_plan(run_ref: str | None = None) -> QueryPlan:
    return QueryPlan(
        schema_version="query-plan.v1",
        intent=QueryIntent.RUN_STATUS,
        run_ref=(
            RunReference(mode="active", raw_mention=run_ref)
            if run_ref is not None
            else None
        ),
        subjects=[],
        scope={
            "phases": [],
            "loadStates": [],
            "kepMentions": [],
            "keiMentions": [],
            "metricMentions": [],
        },
        filters={
            "scoreMin": None,
            "scoreMax": None,
            "topN": 10,
            "sortBy": "name",
            "sortOrder": "desc",
        },
        presentation={
            "view": UiView.RUN_STATUS,
            "detailLevel": "normal",
            "includeExplanation": True,
            "includeEvidence": False,
        },
        ambiguities=[],
        missing_fields=[],
    )


def _pending_turn_row(
    *,
    job_id: UUID,
    tenant_id: UUID,
    owner_user_id: UUID,
    scope_id: UUID,
    conversation_id: UUID,
    user_message_id: UUID,
    assistant_message_id: UUID,
) -> DifyOrchestrationTurnRow:
    return DifyOrchestrationTurnRow(
        id=job_id,
        tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        permission_scope_id=scope_id,
        conversation_id=conversation_id,
        user_message_id=user_message_id,
        assistant_message_id=assistant_message_id,
        turn_ref=f"turn-{job_id.hex}",
        conversation_ref=CONVERSATION_REF,
        classification="S1",
        status="pending",
    )


class BoundScoringDifyGateway:
    """Simulate Dify calling the formal tool while trying to forge answer prose."""

    formal_orchestration = True

    def __init__(self) -> None:
        self.business_gateway: BusinessCapabilityGateway | None = None

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del question, page_context
        assert request_context is not None
        assert self.business_gateway is not None
        result = await self.business_gateway.execute(
            capability=BusinessCapability.SCORE_QUERY,
            query_plan=_score_query_plan(),
            conversation_ref=request_context.provider_user,
            turn_ref=request_context.turn_ref,
        )
        assert result.status is BusinessResultStatus.OK
        return LocalAssistantOutput(
            markdown="模型声称正式得分 99 分",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=result.query_intent,
                status=AssistantPayloadStatus.OK,
                ui_view=result.ui_view,
                result_ref=result.result_ref,
                context_updates=ContextUpdates(
                    active_run_ref="forged-run-ref",
                    selected_comparison_id="forged-comparison-ref",
                    selected_score_result_id="forged-result-ref",
                    selected_view=UiView.REPORT_DRAFT,
                    pending_upload_ref="forged-upload-ref",
                    rule_version_ref="forged-rule-version",
                ),
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-bound-001",
                message_id="provider-message-bound-001",
                task_id="provider-task-bound-001",
            ),
        )


class BlockingBoundScoringDifyGateway(BoundScoringDifyGateway):
    def __init__(self) -> None:
        super().__init__()
        self.retrieval_started = asyncio.Event()
        self.release_retrieval = asyncio.Event()

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        self.retrieval_started.set()
        await self.release_retrieval.wait()
        return await super().generate(
            question=question,
            page_context=page_context,
            request_context=request_context,
        )


class BoundRunStatusDifyGateway:
    """Simulate the formal Chatflow reading the current PostgreSQL command status."""

    formal_orchestration = True

    def __init__(self) -> None:
        self.business_gateway: BusinessCapabilityGateway | None = None

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del question
        assert request_context is not None
        assert page_context is not None and page_context.active_run_ref is not None
        assert self.business_gateway is not None
        query_plan = _run_status_query_plan(page_context.active_run_ref)
        result = await self.business_gateway.execute(
            capability=BusinessCapability.CONTEXT_READ,
            query_plan=query_plan,
            conversation_ref=request_context.provider_user,
            turn_ref=request_context.turn_ref,
        )
        assert result.status is BusinessResultStatus.OK
        return LocalAssistantOutput(
            markdown="Provider must not define the authoritative run state.",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.RUN_STATUS,
                status=AssistantPayloadStatus.OK,
                ui_view=UiView.RUN_STATUS,
                result_ref=result.result_ref,
                context_updates=ContextUpdates(
                    active_run_ref="forged-run-ref",
                    selected_view=UiView.REPORT_DRAFT,
                    pending_upload_ref="forged-upload-ref",
                ),
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-run-status-001",
                message_id="provider-message-run-status-001",
                task_id="provider-task-run-status-001",
            ),
        )


class FailingFormalDifyGateway:
    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        raise DomainError(
            code="DIFY_CITATION_REQUIRED",
            message="provider raw secret must not escape",
            status_code=502,
            details={"providerRaw": "synthetic secret must not persist"},
        )


class MissingTaskFormalDifyGateway:
    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        request_context: FormalGatewayRequestContext | None = None,
        **_: object,
    ) -> LocalAssistantOutput:
        assert request_context is not None
        return LocalAssistantOutput(
            markdown="Provider output without a workflow task ID",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status=AssistantPayloadStatus.INSUFFICIENT,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-missing-task",
                message_id="provider-message-missing-task",
                task_id=None,
            ),
        )


class KnowledgeConflictDifyGateway:
    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        request_context: FormalGatewayRequestContext | None = None,
        **_: object,
    ) -> LocalAssistantOutput:
        assert request_context is not None
        citations = [
            FormalKnowledgeCitationV1(
                citation_id=f"dify-citation-{'1' if index == 1 else '2'}{'0' * 31}",
                dataset_id="afdc4fa9-818c-44d2-a481-f0ec9ed05442",
                document_id=f"document-approved-00{index}",
                document_name=f"已审批规则来源 {index}.md",
                segment_id=f"segment-approved-00{index}",
            )
            for index in (1, 2)
        ]
        return LocalAssistantOutput(
            markdown="Provider 试图自行选择唯一规则并声称 99 分",
            citations=citations,
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.RULE_QUERY,
                status=AssistantPayloadStatus.CONFLICT,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-conflict-001",
                message_id="provider-message-conflict-001",
                task_id="provider-task-conflict-001",
            ),
        )


class BusinessStatusDifyGateway:
    formal_orchestration = True

    def __init__(
        self,
        *,
        status: AssistantPayloadStatus,
        result_ref: str | None = None,
        intent: QueryIntent = QueryIntent.SCORE_OVERVIEW,
    ) -> None:
        self._status = status
        self._result_ref = result_ref
        self._intent = intent

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        request_context: FormalGatewayRequestContext | None = None,
        **_: object,
    ) -> LocalAssistantOutput:
        assert request_context is not None
        return LocalAssistantOutput(
            markdown="正式得分 99 分",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=self._intent,
                status=self._status,
                ui_view=UiView.TEXT,
                result_ref=self._result_ref,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-status-001",
                message_id="provider-message-status-001",
                task_id="provider-task-status-001",
            ),
        )


class ReplayedProviderTraceGateway:
    formal_orchestration = True

    def __init__(
        self,
        *,
        conversation_ids: list[str],
        message_ids: list[str],
        task_ids: list[str],
    ) -> None:
        self._conversation_ids = conversation_ids
        self._message_ids = message_ids
        self._task_ids = task_ids
        self._call = 0

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        request_context: FormalGatewayRequestContext | None = None,
        **_: object,
    ) -> LocalAssistantOutput:
        assert request_context is not None
        index = self._call
        self._call += 1
        return LocalAssistantOutput(
            markdown="Provider untrusted business prose",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status=AssistantPayloadStatus.INSUFFICIENT,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id=self._conversation_ids[index],
                message_id=self._message_ids[index],
                task_id=self._task_ids[index],
            ),
        )


class RecoveringFormalGateway:
    formal_orchestration = True

    def __init__(self) -> None:
        self.ready = False
        self.generated = asyncio.Event()

    async def check_ready(self) -> bool:
        return self.ready

    async def generate(
        self,
        *,
        request_context: FormalGatewayRequestContext | None = None,
        **_: object,
    ) -> LocalAssistantOutput:
        assert request_context is not None
        self.generated.set()
        return LocalAssistantOutput(
            markdown="Provider prose is not persisted for business status",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.RUN_STATUS,
                status=AssistantPayloadStatus.INSUFFICIENT,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id="provider-conversation-recovered",
                message_id="provider-message-recovered",
                task_id="provider-task-recovered",
            ),
        )


class NeverReplayStartedPostGateway:
    formal_orchestration = True

    def __init__(self) -> None:
        self.calls = 0

    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        self.calls += 1
        raise AssertionError("a dispatching provider POST must never be replayed")


@pytest.mark.asyncio
async def test_dispatcher_recovers_when_provider_becomes_ready_without_restart(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    gateway = RecoveringFormalGateway()
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=True,
            dispatcher_poll_interval_seconds=0.01,
        ),
        engine=database_engine,
        gateway=gateway,
    )
    await runtime.start()
    assert runtime.dispatcher is not None
    ready_before, _ = await runtime.readiness()
    assert ready_before is False

    gateway.ready = True
    ready_after, _ = await runtime.readiness()
    assert ready_after is True
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Provider recovery",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="provider recovered request",
        page_context=None,
        idempotency_key="provider-recovery-001",
    )
    await asyncio.wait_for(gateway.generated.wait(), timeout=2)
    for _ in range(100):
        completed = await runtime.service.get_command(principal=principal, job_id=job.id)
        if completed.status == "succeeded":
            break
        await asyncio.sleep(0.01)
    assert completed.status == "succeeded"
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assert [message.role.value for message in messages] == ["user", "assistant"]
    await runtime.stop()


@pytest.mark.asyncio
async def test_reclaimed_dispatching_turn_is_audited_dead_without_second_post(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    gateway = NeverReplayStartedPostGateway()
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=gateway,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Interrupted provider dispatch",
    )
    job, user_message, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="synthetic interrupted request",
        page_context=None,
        idempotency_key="interrupted-provider-dispatch-001",
    )
    provider_user = derive_provider_user(
        conversation_id=conversation.id,
        secret="local-mvp-provider-user-derivation-secret",
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        first_claim = await uow.jobs.claim_next(
            tenant_id=principal.tenant_id,
            worker_id="interrupted-worker",
            lease_duration=timedelta(milliseconds=20),
            job_type="conversation.message.generate.v1",
            owner_user_id=principal.user_id,
        )
        assert first_claim is not None and first_claim.attempt == 1
        await uow.dify_turns.register(
            record=DifyTurnRecord(
                id=job.id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                permission_scope_id=UUID(conversation.permission_scope_id),
                conversation_id=UUID(conversation.id),
                user_message_id=UUID(user_message.id),
                assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
                turn_ref=f"turn-{job.id.hex}",
                conversation_ref=provider_user,
                classification=conversation.classification.value,
                status="pending",
                source_capability=None,
                query_intent=None,
                result_id=None,
                run_status_job_id=None,
                provider_conversation_id=None,
                provider_message_id=None,
                provider_task_id=None,
            )
        )
        assert await uow.dify_turns.begin_dispatch(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref=f"turn-{job.id.hex}",
        )
        await uow.commit()
    await asyncio.sleep(0.05)

    assert await runtime.build_dispatcher(worker_id="replacement-worker").run_once()

    async with session_factory() as session:
        stored_job = await session.get(JobRow, job.id)
        stored_turn = await session.get(DifyOrchestrationTurnRow, job.id)
        terminal_event = await session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.aggregate_id == UUID(conversation.id),
                OutboxEventRow.event_type == "conversation.answer.failed",
            )
        )
    assert stored_job is not None
    assert stored_job.status == "dead"
    assert stored_job.attempt == 2
    assert stored_job.error_code == "DIFY_DISPATCH_OUTCOME_UNKNOWN"
    assert stored_turn is not None and stored_turn.status == "dispatching"
    assert terminal_event is not None and terminal_event.payload_json["status"] == "dead"
    assert gateway.calls == 0
    await runtime.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("conversation_ids", "message_ids", "task_ids"),
    [
        (
            ["provider-conversation-shared", "provider-conversation-shared"],
            ["provider-message-one", "provider-message-two"],
            ["provider-task-one", "provider-task-two"],
        ),
        (
            ["provider-conversation-one", "provider-conversation-two"],
            ["provider-message-shared", "provider-message-shared"],
            ["provider-task-one", "provider-task-two"],
        ),
        (
            ["provider-conversation-one", "provider-conversation-two"],
            ["provider-message-one", "provider-message-two"],
            ["provider-task-shared", "provider-task-shared"],
        ),
    ],
)
async def test_provider_context_or_message_cannot_bind_two_local_conversations(
    database_engine: AsyncEngine,
    conversation_ids: list[str],
    message_ids: list[str],
    task_ids: list[str],
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    gateway = ReplayedProviderTraceGateway(
        conversation_ids=conversation_ids,
        message_ids=message_ids,
        task_ids=task_ids,
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=gateway,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    first = await runtime.service.create_conversation(principal=principal, title="First local")
    second = await runtime.service.create_conversation(principal=principal, title="Second local")
    first_job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(first.id),
        content="first request",
        page_context=None,
        idempotency_key="provider-replay-first",
    )
    second_job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(second.id),
        content="second request",
        page_context=None,
        idempotency_key="provider-replay-second",
    )
    dispatcher = runtime.build_dispatcher(worker_id="provider-replay-worker")
    assert await dispatcher.run_once()
    assert await dispatcher.run_once()
    first_status = await runtime.service.get_command(principal=principal, job_id=first_job.id)
    second_status = await runtime.service.get_command(principal=principal, job_id=second_job.id)
    second_messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(second.id),
        limit=100,
        cursor=None,
    )
    assert first_status.status == "succeeded"
    assert second_status.status == "failed"
    assert [message.role.value for message in second_messages] == ["user"]
    await runtime.stop()


@pytest.mark.asyncio
async def test_business_insufficient_uses_server_text_not_dify_public_answer(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=BusinessStatusDifyGateway(status=AssistantPayloadStatus.INSUFFICIENT),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Business insufficient answer",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="缺少评分输入",
        page_context=None,
        idempotency_key="formal-business-insufficient-001",
    )
    assert await runtime.build_dispatcher(
        worker_id="formal-business-insufficient-worker"
    ).run_once()
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    completed_job = await runtime.service.get_command(principal=principal, job_id=job.id)
    assistant = messages[-1]
    assert isinstance(assistant.content, AssistantAnswerContentV1)
    assert "99" not in assistant.content.markdown
    assert "权威测量事实" in assistant.content.markdown
    assert completed_job.status == "succeeded"
    await runtime.stop()


@pytest.mark.asyncio
async def test_business_clarification_is_intent_specific_and_never_uses_dify_numbers(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=BusinessStatusDifyGateway(
            status=AssistantPayloadStatus.CLARIFICATION_REQUIRED,
            intent=QueryIntent.COMPARISON,
        ),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Comparison clarification",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="帮我对比一下",
        page_context=None,
        idempotency_key="formal-comparison-clarification-001",
    )
    assert await runtime.build_dispatcher(
        worker_id="formal-comparison-clarification-worker"
    ).run_once()
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    completed_job = await runtime.service.get_command(principal=principal, job_id=job.id)
    assistant = messages[-1]
    assert isinstance(assistant.content, AssistantAnswerContentV1)
    assert assistant.content.markdown == "请至少提供两个对比对象，或明确查询全部机型。"
    assert "99" not in assistant.content.markdown
    assert assistant.content.score_result_ids == []
    assert completed_job.status == "succeeded"
    await runtime.stop()


@pytest.mark.asyncio
async def test_non_ok_result_ref_must_bind_current_formal_turn(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    stale_result_id = str(uuid4())
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=BusinessStatusDifyGateway(
            status=AssistantPayloadStatus.CLARIFICATION_REQUIRED,
            result_ref=stale_result_id,
        ),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Reject stale clarification result",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="需要澄清",
        page_context=None,
        idempotency_key="formal-stale-clarification-001",
    )
    assert await runtime.build_dispatcher(worker_id="formal-stale-clarification-worker").run_once()
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    failed_job = await runtime.service.get_command(principal=principal, job_id=job.id)
    assert [message.role.value for message in messages] == ["user"]
    assert failed_job.status == "failed"
    assert failed_job.error_code == "OUTPUT_VALIDATION_FAILED"
    await runtime.stop()


@pytest.mark.asyncio
async def test_formal_provider_failure_marks_turn_failed_without_assistant(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=FailingFormalDifyGateway(),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Failed formal Dify turn",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="触发受控失败",
        page_context=None,
        idempotency_key="formal-provider-failure-001",
    )

    dispatcher = runtime.build_dispatcher(worker_id="formal-dify-failure-worker")
    assert await dispatcher.run_once() is True
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    failed_job = await runtime.service.get_command(
        principal=principal,
        job_id=job.id,
    )
    async with session_factory() as session:
        turn = await session.scalar(select(DifyOrchestrationTurnRow))
    assert [message.role.value for message in messages] == ["user"]
    assert failed_job.status == "failed"
    assert failed_job.error_code == "DIFY_CITATION_REQUIRED"
    assert turn is not None
    assert turn.status == "failed"
    assert turn.provider_conversation_id is None
    await runtime.stop()


@pytest.mark.asyncio
async def test_formal_provider_task_id_is_required_before_assistant_persistence(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=MissingTaskFormalDifyGateway(),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Missing Provider task",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="缺少 Provider task 的受控请求",
        page_context=None,
        idempotency_key="formal-missing-provider-task-001",
    )
    assert await runtime.build_dispatcher(worker_id="missing-provider-task-worker").run_once()
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    failed_job = await runtime.service.get_command(principal=principal, job_id=job.id)
    async with session_factory() as session:
        turn = await session.get(DifyOrchestrationTurnRow, job.id)
    assert [message.role.value for message in messages] == ["user"]
    assert failed_job.status == "failed"
    assert failed_job.error_code == "DIFY_PROVIDER_TASK_REQUIRED"
    assert turn is not None
    assert turn.status == "failed"
    assert turn.provider_task_id is None
    events = await runtime.service.list_public_events(
        principal=principal,
        conversation_id=UUID(conversation.id),
        last_event_id=None,
        limit=100,
    )
    assert [
        event.progress.stage
        for event in events
        if event.correlation_id == str(job.id) and event.progress is not None
    ] == ["understanding", "retrieving", "validating"]
    await runtime.stop()


@pytest.mark.asyncio
async def test_knowledge_conflict_persists_controlled_copy_and_two_citations_only(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=KnowledgeConflictDifyGateway(),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Knowledge conflict",
    )
    await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="规则来源是否冲突？",
        page_context=None,
        idempotency_key="formal-knowledge-conflict-001",
    )
    assert await runtime.build_dispatcher(worker_id="formal-conflict-worker").run_once()
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assistant = messages[-1]
    assert isinstance(assistant.content, AssistantAnswerContentV1)
    assert assistant.content.markdown == (
        "检索到的已审批资料存在实质冲突，暂不形成唯一结论，请复核相关来源。"
    )
    assert "99" not in assistant.content.markdown
    assert len(assistant.content.citations) == 2
    assert assistant.content.score_result_ids == []
    await runtime.stop()


@pytest.mark.asyncio
async def test_public_progress_commits_before_gateway_completion_and_answer_persistence(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    gateway = BlockingBoundScoringDifyGateway()
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp_scoring",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            scoring_enabled=True,
            scoring_source_scope_name="本地 MVP 范围",
            scoring_source_classification="S1",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=gateway,
    )
    await runtime.start()
    gateway.business_gateway = runtime.build_scoring_business_gateway(
        require_turn_binding=True
    )
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Durable progress boundaries",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="CN5C 的基础档位是多少？",
        page_context=None,
        idempotency_key="formal-progress-boundaries-001",
    )

    dispatch = asyncio.create_task(
        runtime.build_dispatcher(worker_id="formal-progress-worker").run_once()
    )
    await asyncio.wait_for(gateway.retrieval_started.wait(), timeout=3)
    in_flight_events = await runtime.service.list_public_events(
        principal=principal,
        conversation_id=UUID(conversation.id),
        last_event_id=None,
        limit=100,
    )
    in_flight_progress = [
        event.progress
        for event in in_flight_events
        if event.correlation_id == str(job.id) and event.progress is not None
    ]
    assert [progress.stage for progress in in_flight_progress] == [
        "understanding",
        "retrieving",
    ]
    assert all(progress.basis == "pending" for progress in in_flight_progress)
    in_flight_messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assert [message.role.value for message in in_flight_messages] == ["user"]

    gateway.release_retrieval.set()
    assert await dispatch is True
    completed_events = await runtime.service.list_public_events(
        principal=principal,
        conversation_id=UUID(conversation.id),
        last_event_id=None,
        limit=100,
    )
    command_events = [
        event for event in completed_events if event.correlation_id == str(job.id)
    ]
    assert [event.progress.stage for event in command_events if event.progress] == [
        "understanding",
        "retrieving",
        "validating",
        "composing",
    ]
    assert [
        event.event_type for event in command_events if event.progress is not None
    ] == [
        "conversation.analysis.started",
        "conversation.retrieval.started",
        "conversation.gateway.received",
        "conversation.answer.composing",
    ]
    completed_messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assert [message.role.value for message in completed_messages] == ["user", "assistant"]
    await runtime.stop()


@pytest.mark.asyncio
async def test_formal_dispatcher_uses_current_bound_snapshot_not_dify_score_text(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    gateway = BoundScoringDifyGateway()
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp_scoring",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            scoring_enabled=True,
            scoring_source_scope_name="本地 MVP 范围",
            scoring_source_classification="S1",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=gateway,
    )
    await runtime.start()
    gateway.business_gateway = runtime.build_scoring_business_gateway(require_turn_binding=True)
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Bound formal Dify result",
    )
    completed_job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="CN5C 的基础档位是多少？",
        page_context=None,
        idempotency_key="formal-bound-score-001",
    )

    dispatcher = runtime.build_dispatcher(worker_id="formal-dify-bound-worker")
    assert await dispatcher.run_once() is True
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assistant = messages[-1]
    assert assistant.role.value == "assistant"
    assert isinstance(assistant.content, AssistantAnswerContentV1)
    assert "99 分" not in assistant.content.markdown
    assert "100/100" in assistant.content.markdown
    assert assistant.content.provider_trace is not None
    assert assistant.content.provider_trace.conversation_id == "provider-conversation-bound-001"
    assert assistant.content.assistant_payload is not None
    authoritative_payload = assistant.content.assistant_payload
    assert authoritative_payload.result_ref == assistant.content.score_result_ids[0]
    assert authoritative_payload.ui_view is UiView.SCORE_OVERVIEW
    assert authoritative_payload.context_updates.selected_score_result_id == (
        assistant.content.score_result_ids[0]
    )
    assert authoritative_payload.context_updates.selected_view is UiView.SCORE_OVERVIEW
    assert authoritative_payload.context_updates.rule_version_ref != "forged-rule-version"
    assert authoritative_payload.context_updates.active_run_ref == str(completed_job.id)
    assert authoritative_payload.context_updates.selected_comparison_id is None
    assert authoritative_payload.context_updates.pending_upload_ref is None
    summary = assistant.content.analysis_summary
    assert summary is not None
    assert summary.intent is QueryIntent.SCORE_OVERVIEW
    assert summary.basis == "postgresql_scoring_facts"
    assert summary.verification == "result_snapshot_validated"
    assert summary.result_ref == authoritative_payload.result_ref
    assert summary.citation_count == 0
    assert summary.evidence_count == 2
    events = await runtime.service.list_public_events(
        principal=principal,
        conversation_id=UUID(conversation.id),
        last_event_id=None,
        limit=100,
    )
    command_events = [
        event for event in events if event.correlation_id == str(completed_job.id)
    ]
    assert [event.progress.stage for event in command_events if event.progress is not None] == [
        "understanding",
        "retrieving",
        "validating",
        "composing",
    ]
    verified_progress = [
        event.progress
        for event in command_events
        if event.progress is not None and event.progress.stage == "composing"
    ]
    assert all(progress.intent is QueryIntent.SCORE_OVERVIEW for progress in verified_progress)
    assert all(progress.capability == "score_query" for progress in verified_progress)
    assert all(progress.basis == "postgresql_scoring_facts" for progress in verified_progress)
    assert all(
        progress.result_ref == authoritative_payload.result_ref
        for progress in verified_progress
    )
    assert all(progress.evidence_count == 2 for progress in verified_progress)
    pre_validation_progress = [
        event.progress
        for event in command_events
        if event.progress is not None and event.progress.stage != "composing"
    ]
    assert all(progress.intent is None for progress in pre_validation_progress)
    assert all(progress.basis == "pending" for progress in pre_validation_progress)
    async with session_factory() as session:
        turn = await session.scalar(select(DifyOrchestrationTurnRow))
    assert turn is not None
    assert turn.status == "completed"
    assert turn.result_id is not None
    assert turn.provider_message_id == "provider-message-bound-001"
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == completed_job.id)
                .values(status="failed")
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == completed_job.id)
                .values(provider_message_id="provider-message-rewritten")
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(ConversationMessageRow)
                .where(ConversationMessageRow.id == UUID(messages[0].id))
                .values(content_json={"kind": "user_text", "text": "rewritten"})
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.id == completed_job.id)
                .values(payload_json={"ownerUserId": str(principal.user_id)})
            )
    async with session_factory.begin() as session:
        await session.execute(
            update(JobRow).where(JobRow.id == completed_job.id).values(priority=7)
        )
    await runtime.stop()


@pytest.mark.asyncio
async def test_run_status_context_read_returns_bound_postgresql_result(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    first_gateway = BusinessStatusDifyGateway(status=AssistantPayloadStatus.INSUFFICIENT)
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp_scoring",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            scoring_enabled=True,
            scoring_source_scope_name="本地 MVP 范围",
            scoring_source_classification="S1",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=first_gateway,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Run status binding",
    )
    target_job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="先执行一次受控任务",
        page_context=None,
        idempotency_key="formal-run-status-target-001",
    )
    assert await runtime.build_dispatcher(worker_id="run-status-target-worker").run_once()
    target = await runtime.service.get_command(principal=principal, job_id=target_job.id)
    assert target.status == "succeeded"

    run_status_gateway = BoundRunStatusDifyGateway()
    runtime.gateway = run_status_gateway
    run_status_gateway.business_gateway = runtime.build_scoring_business_gateway(
        require_turn_binding=True
    )
    status_job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="查看当前评测任务状态",
        page_context=ControlledPageContext(active_run_ref=str(target_job.id)),
        idempotency_key="formal-run-status-query-001",
    )
    assert await runtime.build_dispatcher(worker_id="run-status-query-worker").run_once()
    completed_status_job = await runtime.service.get_command(
        principal=principal,
        job_id=status_job.id,
    )
    assert (completed_status_job.status, completed_status_job.error_code) == (
        "succeeded",
        None,
    )
    messages, _ = await runtime.service.list_messages(
        principal=principal,
        conversation_id=UUID(conversation.id),
        limit=100,
        cursor=None,
    )
    assistant = messages[-1]
    assert isinstance(assistant.content, AssistantAnswerContentV1)
    assert assistant.content.score_result_ids == []
    assert assistant.content.run_status_result_ids == [str(target_job.id)]
    assert "Provider must not" not in assistant.content.markdown
    payload = assistant.content.assistant_payload
    assert payload is not None
    assert payload.intent is QueryIntent.RUN_STATUS
    assert payload.ui_view is UiView.RUN_STATUS
    assert payload.result_ref == str(target_job.id)
    assert payload.context_updates.active_run_ref == str(target_job.id)
    assert payload.context_updates.selected_view is UiView.RUN_STATUS
    result = await runtime.service.get_run_status_result(
        principal=principal,
        result_id=target_job.id,
    )
    assert result.command_id == str(target_job.id)
    assert result.conversation_id == conversation.id
    assert result.status == "succeeded"
    async with session_factory() as session:
        status_turn = await session.get(DifyOrchestrationTurnRow, status_job.id)
    assert status_turn is not None
    assert status_turn.status == "completed"
    assert status_turn.run_status_job_id == target_job.id
    assert status_turn.result_id is None

    business_gateway = runtime.build_scoring_business_gateway(require_turn_binding=True)
    with pytest.raises(ValueError, match="sourceCapability does not support queryIntent"):
        await business_gateway.execute(
            capability=BusinessCapability.SCORE_QUERY,
            query_plan=_run_status_query_plan(str(target_job.id)),
            conversation_ref=status_turn.conversation_ref,
            turn_ref=f"turn-{status_job.id.hex}",
        )
    wrong_turn = await business_gateway.execute(
        capability=BusinessCapability.CONTEXT_READ,
        query_plan=_run_status_query_plan(str(target_job.id)),
        conversation_ref=status_turn.conversation_ref,
        turn_ref="turn-does-not-exist",
    )
    assert wrong_turn.status is BusinessResultStatus.INSUFFICIENT
    await runtime.stop()


@pytest.mark.asyncio
async def test_formal_tool_result_is_bound_to_exact_turn_and_conversation(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp_scoring",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            scoring_enabled=True,
            scoring_source_scope_name="本地 MVP 范围",
            scoring_source_classification="S1",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Synthetic formal turn",
    )
    job, user_message, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="CN5C 基础档位",
        page_context=None,
        idempotency_key="formal-manual-turn-binding-001",
    )
    turn_id = job.id
    turn_ref = f"turn-{turn_id.hex}"
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.dify_turns.register(
            record=DifyTurnRecord(
                id=turn_id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                permission_scope_id=next(iter(principal.allowed_scope_ids)),
                conversation_id=UUID(conversation.id),
                user_message_id=UUID(user_message.id),
                assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
                turn_ref=turn_ref,
                conversation_ref=CONVERSATION_REF,
                classification="S1",
                status="pending",
                source_capability=None,
                query_intent=None,
                result_id=None,
                run_status_job_id=None,
                provider_conversation_id=None,
                provider_message_id=None,
                provider_task_id=None,
            )
        )
        assert await uow.dify_turns.begin_dispatch(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref=turn_ref,
        )
        assert not await uow.dify_turns.begin_dispatch(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref=turn_ref,
        )
        await uow.commit()

    gateway = runtime.build_scoring_business_gateway(require_turn_binding=True)
    for forged_run_ref in (str(job.id), str(uuid4())):
        rejected_run_status = await gateway.execute(
            capability=BusinessCapability.CONTEXT_READ,
            query_plan=_run_status_query_plan(forged_run_ref),
            conversation_ref=CONVERSATION_REF,
            turn_ref=turn_ref,
        )
        assert rejected_run_status.status is BusinessResultStatus.INSUFFICIENT
        assert rejected_run_status.result_ref is None
    query_plan = _score_query_plan()
    result = await gateway.execute(
        capability=BusinessCapability.SCORE_QUERY,
        query_plan=query_plan,
        conversation_ref=CONVERSATION_REF,
        turn_ref=turn_ref,
    )
    assert result.result_ref is not None
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.dify_turns.validate_result_binding(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref=turn_ref,
            source_capability="score_query",
            query_intent="score_overview",
            result_id=UUID(result.result_ref),
        )
        assert not await uow.dify_turns.validate_result_binding(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref="turn-stale-0000000000000000000000000000",
            source_capability="score_query",
            query_intent="score_overview",
            result_id=UUID(result.result_ref),
        )

    with pytest.raises(EntityNotFoundError):
        await gateway.execute(
            capability=BusinessCapability.SCORE_QUERY,
            query_plan=query_plan,
            conversation_ref=CONVERSATION_REF,
            turn_ref="turn-unregistered-0000000000000000000000",
        )
    await runtime.stop()


@pytest.mark.asyncio
async def test_database_rejects_turn_or_parent_conversation_boundary_drift(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Immutable turn boundary",
    )
    job, user_message, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="验证 turn 边界",
        page_context=None,
        idempotency_key="formal-turn-boundary-001",
    )
    turn_id = job.id
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.dify_turns.register(
            record=DifyTurnRecord(
                id=turn_id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                permission_scope_id=UUID(conversation.permission_scope_id),
                conversation_id=UUID(conversation.id),
                user_message_id=UUID(user_message.id),
                assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
                turn_ref=f"turn-{turn_id.hex}",
                conversation_ref=CONVERSATION_REF,
                classification="S1",
                status="pending",
                source_capability=None,
                query_intent=None,
                result_id=None,
                run_status_job_id=None,
                provider_conversation_id=None,
                provider_message_id=None,
                provider_task_id=None,
            )
        )
        await uow.commit()

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == turn_id)
                .values(classification="S2")
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(ConversationRow)
                .where(ConversationRow.id == UUID(conversation.id))
                .values(classification="S2")
            )
    await runtime.stop()


@pytest.mark.asyncio
async def test_database_requires_empty_pending_initial_turn_and_protects_parents(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Initial state boundary",
    )
    submissions = []
    for index in range(5):
        submissions.append(
            await runtime.service.submit_message(
                principal=principal,
                conversation_id=UUID(conversation.id),
                content=f"initial state {index}",
                page_context=None,
                idempotency_key=f"initial-state-{index}",
            )
        )
    scope_id = UUID(conversation.permission_scope_id)
    invalid_rows = []
    for job, user_message, _ in submissions[:4]:
        invalid_rows.append(
            _pending_turn_row(
                job_id=job.id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                scope_id=scope_id,
                conversation_id=UUID(conversation.id),
                user_message_id=UUID(user_message.id),
                assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
            )
        )
    invalid_rows[0].status = "dispatching"
    invalid_rows[1].status = "failed"
    invalid_rows[2].status = "completed"
    invalid_rows[2].provider_conversation_id = "provider-conversation-direct"
    invalid_rows[2].provider_message_id = "provider-message-direct"
    invalid_rows[3].provider_task_id = "provider-task-prebound"
    for row in invalid_rows:
        with pytest.raises(IntegrityError):
            async with session_factory.begin() as session:
                session.add(row)

    job, user_message, _ = submissions[4]
    valid = _pending_turn_row(
        job_id=job.id,
        tenant_id=principal.tenant_id,
        owner_user_id=principal.user_id,
        scope_id=scope_id,
        conversation_id=UUID(conversation.id),
        user_message_id=UUID(user_message.id),
        assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
    )
    async with session_factory.begin() as session:
        session.add(valid)
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.dify_turns.begin_dispatch(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=UUID(conversation.id),
            turn_ref=valid.turn_ref,
        )
        await uow.commit()
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == job.id)
                .values(provider_task_id="provider-task-before-completion")
            )
    planned_assistant_id = UUID(str(job.payload["assistantMessageId"]))
    async with session_factory.begin() as session:
        session.add(
            ConversationMessageRow(
                id=planned_assistant_id,
                tenant_id=principal.tenant_id,
                conversation_id=UUID(conversation.id),
                role="assistant",
                message_type="assistant_answer",
                content_json={"kind": "assistant_answer", "markdown": "controlled"},
                status="accepted",
                classification="S1",
                permission_scope_id=scope_id,
                correlation_id=str(job.id),
            )
        )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == job.id)
                .values(
                    status="completed",
                    provider_conversation_id="provider-conversation-without-task",
                    provider_message_id="provider-message-without-task",
                    provider_task_id=None,
                )
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(ConversationMessageRow)
                .where(ConversationMessageRow.id == UUID(user_message.id))
                .values(correlation_id="rewritten-correlation")
            )
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            payload = dict(job.payload)
            payload["ownerUserId"] = str(uuid4())
            await session.execute(
                update(JobRow).where(JobRow.id == job.id).values(payload_json=payload)
            )
    await runtime.stop()


@pytest.mark.asyncio
async def test_turn_insert_and_parent_job_update_are_serialized(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Concurrent command binding",
    )
    scope_id = UUID(conversation.permission_scope_id)
    first_job, first_message, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="turn insert owns share lock",
        page_context=None,
        idempotency_key="turn-lock-first",
    )
    second_job, second_message, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="job update owns row lock",
        page_context=None,
        idempotency_key="turn-lock-second",
    )

    first_session = session_factory()
    first_transaction = await first_session.begin()
    first_session.add(
        _pending_turn_row(
            job_id=first_job.id,
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            scope_id=scope_id,
            conversation_id=UUID(conversation.id),
            user_message_id=UUID(first_message.id),
            assistant_message_id=UUID(str(first_job.payload["assistantMessageId"])),
        )
    )
    await first_session.flush()
    first_payload = dict(first_job.payload)
    first_payload["ownerUserId"] = str(uuid4())
    with pytest.raises(DBAPIError) as update_timeout:
        async with session_factory.begin() as session:
            await session.execute(text("SET LOCAL lock_timeout = '200ms'"))
            await session.execute(
                update(JobRow)
                .where(JobRow.id == first_job.id)
                .values(payload_json=first_payload)
            )
    assert getattr(update_timeout.value.orig, "sqlstate", None) == "55P03"
    await first_transaction.commit()
    await first_session.close()
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.id == first_job.id)
                .values(payload_json=first_payload)
            )

    second_session = session_factory()
    second_transaction = await second_session.begin()
    second_payload = dict(second_job.payload)
    second_payload["ownerUserId"] = str(uuid4())
    await second_session.execute(
        update(JobRow).where(JobRow.id == second_job.id).values(payload_json=second_payload)
    )

    def second_turn_row() -> DifyOrchestrationTurnRow:
        return _pending_turn_row(
            job_id=second_job.id,
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            scope_id=scope_id,
            conversation_id=UUID(conversation.id),
            user_message_id=UUID(second_message.id),
            assistant_message_id=UUID(str(second_job.payload["assistantMessageId"])),
        )

    with pytest.raises(DBAPIError) as insert_timeout:
        async with session_factory.begin() as session:
            await session.execute(text("SET LOCAL lock_timeout = '200ms'"))
            session.add(second_turn_row())
            await session.flush()
    assert getattr(insert_timeout.value.orig, "sqlstate", None) == "55P03"
    await second_transaction.commit()
    await second_session.close()
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(second_turn_row())
            await session.flush()
    await runtime.stop()


@pytest.mark.asyncio
async def test_database_enforces_turn_job_user_and_completed_assistant_bindings(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation_a = await runtime.service.create_conversation(
        principal=principal, title="Turn binding A"
    )
    conversation_b = await runtime.service.create_conversation(
        principal=principal, title="Turn binding B"
    )
    job_a, message_a, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation_a.id),
        content="A user message",
        page_context=None,
        idempotency_key="turn-binding-a-001",
    )
    job_b, message_b, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation_b.id),
        content="B user message",
        page_context=None,
        idempotency_key="turn-binding-b-001",
    )
    scope_id = UUID(conversation_a.permission_scope_id)
    planned_assistant_id = UUID(str(job_a.payload["assistantMessageId"]))

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(
                _pending_turn_row(
                    job_id=job_a.id,
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    scope_id=scope_id,
                    conversation_id=UUID(conversation_a.id),
                    user_message_id=uuid4(),
                    assistant_message_id=planned_assistant_id,
                )
            )

    cross_payload = dict(job_a.payload)
    cross_payload["userMessageId"] = message_b.id
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow).where(JobRow.id == job_a.id).values(payload_json=cross_payload)
            )
            session.add(
                _pending_turn_row(
                    job_id=job_a.id,
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    scope_id=scope_id,
                    conversation_id=UUID(conversation_a.id),
                    user_message_id=UUID(message_b.id),
                    assistant_message_id=planned_assistant_id,
                )
            )

    job_same, message_same, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation_a.id),
        content="same conversation, different command",
        page_context=None,
        idempotency_key="turn-binding-a-002",
    )
    wrong_correlation_payload = dict(job_a.payload)
    wrong_correlation_payload["userMessageId"] = message_same.id
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.id == job_a.id)
                .values(payload_json=wrong_correlation_payload)
            )
            session.add(
                _pending_turn_row(
                    job_id=job_a.id,
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    scope_id=scope_id,
                    conversation_id=UUID(conversation_a.id),
                    user_message_id=UUID(message_same.id),
                    assistant_message_id=planned_assistant_id,
                )
            )

    role_swap_id = uuid4()
    async with session_factory.begin() as session:
        session.add(
            ConversationMessageRow(
                id=role_swap_id,
                tenant_id=principal.tenant_id,
                conversation_id=UUID(conversation_a.id),
                role="assistant",
                message_type="assistant_answer",
                content_json={"kind": "assistant_answer", "markdown": "controlled"},
                status="accepted",
                classification="S1",
                permission_scope_id=scope_id,
                correlation_id=str(job_a.id),
            )
        )
    role_payload = dict(job_a.payload)
    role_payload["userMessageId"] = str(role_swap_id)
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow).where(JobRow.id == job_a.id).values(payload_json=role_payload)
            )
            session.add(
                _pending_turn_row(
                    job_id=job_a.id,
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    scope_id=scope_id,
                    conversation_id=UUID(conversation_a.id),
                    user_message_id=role_swap_id,
                    assistant_message_id=planned_assistant_id,
                )
            )

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.dify_turns.register(
            record=DifyTurnRecord(
                id=job_a.id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                permission_scope_id=scope_id,
                conversation_id=UUID(conversation_a.id),
                user_message_id=UUID(message_a.id),
                assistant_message_id=planned_assistant_id,
                turn_ref=f"turn-{job_a.id.hex}",
                conversation_ref=CONVERSATION_REF,
                classification="S1",
                status="pending",
                source_capability=None,
                query_intent=None,
                result_id=None,
                run_status_job_id=None,
                provider_conversation_id=None,
                provider_message_id=None,
                provider_task_id=None,
            )
        )
        await uow.commit()

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == job_a.id)
                .values(status="completed")
            )

    cross_assistant_id = uuid4()
    async with session_factory.begin() as session:
        session.add(
            ConversationMessageRow(
                id=cross_assistant_id,
                tenant_id=principal.tenant_id,
                conversation_id=UUID(conversation_b.id),
                role="assistant",
                message_type="assistant_answer",
                content_json={"kind": "assistant_answer", "markdown": "cross owner boundary"},
                status="accepted",
                classification="S1",
                permission_scope_id=UUID(conversation_b.permission_scope_id),
                correlation_id=str(job_a.id),
            )
        )
    cross_completed_payload = dict(job_a.payload)
    cross_completed_payload["assistantMessageId"] = str(cross_assistant_id)
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.id == job_a.id)
                .values(payload_json=cross_completed_payload)
            )
            await session.execute(
                update(DifyOrchestrationTurnRow)
                .where(DifyOrchestrationTurnRow.id == job_a.id)
                .values(
                    status="completed",
                    assistant_message_id=cross_assistant_id,
                    provider_conversation_id="provider-conversation-cross",
                    provider_message_id="provider-message-cross",
                )
            )

    assert job_b.id != job_same.id
    await runtime.stop()


@pytest.mark.asyncio
async def test_0006_preserves_legacy_completed_turn_without_fabricating_task_id(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
        ),
        engine=database_engine,
        gateway=ReplayedProviderTraceGateway(
            conversation_ids=["provider-conversation-legacy-001"],
            message_ids=["provider-message-legacy-001"],
            task_ids=["provider-task-removed-at-0005"],
        ),
    )
    await runtime.start()
    assert runtime.service is not None
    principal = await runtime.resolve_principal()
    conversation = await runtime.service.create_conversation(
        principal=principal,
        title="Legacy 0005 migration row",
    )
    job, _, _ = await runtime.service.submit_message(
        principal=principal,
        conversation_id=UUID(conversation.id),
        content="历史任务状态",
        page_context=None,
        idempotency_key="formal-legacy-task-migration-001",
    )
    assert await runtime.build_dispatcher(worker_id="legacy-migration-worker").run_once()
    await runtime.stop()

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    try:
        await asyncio.to_thread(
            command.downgrade,
            config,
            "0005_task005c_dify_turn_binding",
        )
        async with migration_engine.begin() as connection:
            await connection.execute(
                text(
                    "ALTER TABLE imaging_business.dify_orchestration_turns "
                    "DISABLE TRIGGER trg_dify_turns_state_machine"
                )
            )
            await connection.execute(
                text(
                    "UPDATE imaging_business.dify_orchestration_turns "
                    "SET provider_task_id = NULL WHERE id = :turn_id"
                ),
                {"turn_id": job.id},
            )
            await connection.execute(
                text(
                    "ALTER TABLE imaging_business.dify_orchestration_turns "
                    "ENABLE TRIGGER trg_dify_turns_state_machine"
                )
            )

        await asyncio.to_thread(command.upgrade, config, "head")
        async with migration_engine.connect() as connection:
            upgraded = (
                await connection.execute(
                    text(
                        "SELECT status, provider_task_id, "
                        "provider_task_id_missing_legacy "
                        "FROM imaging_business.dify_orchestration_turns "
                        "WHERE id = :turn_id"
                    ),
                    {"turn_id": job.id},
                )
            ).one()
        assert upgraded.status == "completed"
        assert upgraded.provider_task_id is None
        assert upgraded.provider_task_id_missing_legacy is True

        await asyncio.to_thread(
            command.downgrade,
            config,
            "0005_task005c_dify_turn_binding",
        )
        async with migration_engine.connect() as connection:
            downgraded = (
                await connection.execute(
                    text(
                        "SELECT status, provider_task_id "
                        "FROM imaging_business.dify_orchestration_turns "
                        "WHERE id = :turn_id"
                    ),
                    {"turn_id": job.id},
                )
            ).one()
            legacy_column_count = await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'imaging_business' "
                    "AND table_name = 'dify_orchestration_turns' "
                    "AND column_name = 'provider_task_id_missing_legacy'"
                )
            )
        assert downgraded.status == "completed"
        assert downgraded.provider_task_id is None
        assert legacy_column_count == 0
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")

"""Formal Conversation application service and recoverable local dispatcher."""

import asyncio
import contextlib
import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import ClassVar, Literal, Protocol
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from contracts.domain_v1.conversation import (
    AssistantAnswerContentV1,
    ConversationStatus,
    ConversationV1,
    MessageStatus,
    MessageType,
    MessageV1,
    PublicAnalysisSummaryV1,
    SourceChannel,
    UserTextContentV1,
)
from contracts.domain_v1.enums import Classification
from contracts.formal_api import (
    FormalProgressContext,
    FormalPublicEvent,
    LocalAssistantOutput,
    MessageCommandStatus,
    RunStatusResultV1,
)
from contracts.models import MessageRole
from contracts.orchestration import (
    AssistantPayload,
    AssistantPayloadStatus,
    ContextUpdates,
    ControlledPageContext,
    QueryIntent,
    UiView,
)
from contracts.scoring_slice import (
    BASE_TIER_LIMITATION,
    BaseTierResultRequestV1,
    BaseTierResultV1,
    ScoreAvailability,
)
from imaging_domain.errors import DomainError
from imaging_domain.formal_copy import controlled_formal_markdown
from imaging_domain.formal_failure import (
    FORMAL_PROVIDER_ERROR_CODES,
    FORMAL_REPOSITORY_ERROR_CODES,
    sanitize_fixed_formal_error_code,
)
from imaging_domain.formal_persistence import (
    ConversationPage,
    DifyTurnRecord,
    FormalUnitOfWork,
    FormalUnitOfWorkFactory,
    JobRecord,
    PrincipalScopeRecord,
    PublicEventRecord,
    TrustedPrincipalRecord,
)
from imaging_domain.identity import derive_provider_user
from imaging_domain.intelligent_answering import ModelOutputRejected
from imaging_domain.meta_help import META_HELP_ANSWER
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    JobClaim,
    RepositoryError,
)

MESSAGE_JOB_TYPE = "conversation.message.generate.v1"
FORMAL_COMMAND_NAMESPACE = UUID("c906747e-564f-4577-b235-ed18eb453ddd")
LOGGER = logging.getLogger("imaging.formal.dispatcher")
_CLASSIFICATION_RANK = {"S1": 1, "S2": 2, "S3": 3, "S4": 4}
_DIFY_DISPATCH_OUTCOME_UNKNOWN_CODES = frozenset(
    {
        "DIFY_NETWORK_ERROR",
        "DIFY_STREAM_INCOMPLETE",
        "DIFY_ADVISOR_NETWORK_ERROR",
        "DIFY_ADVISOR_STREAM_INCOMPLETE",
        "DIFY_ADVISOR_TIMEOUT",
    }
)


class _DifyDispatchOutcomeUnknown(RuntimeError):
    """A prior one-shot provider POST may have started; automatic replay is unsafe."""


@dataclass(frozen=True, slots=True)
class FormalGatewayRequestContext:
    trace_id: str
    turn_ref: str
    provider_user: str
    provider_conversation_id: str | None
    # Legacy direct-adapter tests construct this context without application
    # authority. The dispatcher always replaces these sentinels from the
    # freshly resolved principal before a formal Provider call.
    tenant_id: UUID = field(default_factory=lambda: UUID(int=0))
    user_id: UUID = field(default_factory=lambda: UUID(int=0))
    conversation_id: UUID = field(default_factory=lambda: UUID(int=0))
    allowed_scope_ids: frozenset[UUID] = field(default_factory=frozenset)
    classification: str = "S1"

    @classmethod
    def from_trusted_principal(
        cls,
        *,
        trace_id: str,
        turn_ref: str,
        provider_user: str,
        provider_conversation_id: str | None,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
        conversation_scope_id: UUID,
        classification: str,
    ) -> "FormalGatewayRequestContext":
        authorized_scope = next(
            (scope for scope in principal.scopes if scope.id == conversation_scope_id),
            None,
        )
        if (
            authorized_scope is None
            or classification not in _CLASSIFICATION_RANK
            or authorized_scope.classification_clearance not in _CLASSIFICATION_RANK
            or _CLASSIFICATION_RANK[authorized_scope.classification_clearance]
            < _CLASSIFICATION_RANK[classification]
        ):
            raise RepositoryError(
                "PROVIDER_CONTEXT_INVALID",
                "Conversation authority is invalid.",
            )
        return cls(
            trace_id=trace_id,
            turn_ref=turn_ref,
            provider_user=provider_user,
            provider_conversation_id=provider_conversation_id,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            conversation_id=conversation_id,
            # A formal answer is a fact of this Conversation, not an aggregate
            # over every scope the same principal can access elsewhere.
            allowed_scope_ids=frozenset({conversation_scope_id}),
            classification=classification,
        )


def select_principal_scope(
    principal: TrustedPrincipalRecord,
    *,
    scope_name: str | None,
    classification: str,
) -> PrincipalScopeRecord:
    """Resolve one explicit authorized scope and enforce its classification clearance."""

    if classification not in _CLASSIFICATION_RANK:
        raise RepositoryError(
            "SCORING_SOURCE_AUTHORITY_INVALID", "Scoring source authority is invalid."
        )
    candidates = (
        principal.scopes
        if scope_name is None
        else tuple(scope for scope in principal.scopes if scope.name == scope_name)
    )
    if len(candidates) != 1:
        raise RepositoryError(
            "SCORING_SOURCE_AUTHORITY_INVALID",
            "Scoring source scope is unavailable or ambiguous.",
        )
    scope = candidates[0]
    if (
        _CLASSIFICATION_RANK.get(scope.classification_clearance, 0)
        < _CLASSIFICATION_RANK[classification]
    ):
        raise RepositoryError(
            "SCORING_SOURCE_AUTHORITY_INVALID",
            "Scoring source classification exceeds its scope clearance.",
        )
    return scope


class FormalAnswerGateway(Protocol):
    async def check_ready(self) -> bool: ...

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput: ...


class _ProviderConversationLookup(Protocol):
    async def latest_provider_conversation(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
    ) -> str | None: ...


async def _provider_conversation_for_gateway(
    gateway: FormalAnswerGateway,
    repository: _ProviderConversationLookup,
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    conversation_id: UUID,
) -> str | None:
    """Resolve Provider memory only for gateways that explicitly retain it."""

    if getattr(gateway, "reuse_provider_conversation", True) is False:
        return None
    return await repository.latest_provider_conversation(
        tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        conversation_id=conversation_id,
    )


async def _generate_with_dispatch_fence(
    gateway: FormalAnswerGateway,
    *,
    question: str,
    page_context: ControlledPageContext | None,
    request_context: FormalGatewayRequestContext | None,
    timeout_seconds: float,
) -> LocalAssistantOutput:
    """Fence ambiguous failures after a durable formal Dify dispatch begins."""

    try:
        return await asyncio.wait_for(
            gateway.generate(
                question=question,
                page_context=page_context,
                request_context=request_context,
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        if request_context is not None:
            raise _DifyDispatchOutcomeUnknown from None
        raise
    except DomainError as exc:
        if request_context is not None and _is_dify_dispatch_outcome_unknown(exc):
            raise _DifyDispatchOutcomeUnknown from None
        raise
    except ModelOutputRejected:
        # The Dify response was received and rejected by the local exact-binding
        # validator. This is a known terminal outcome, not an ambiguous POST.
        raise
    except ValidationError:
        # A received provider payload can fail the strict local Pydantic contract.
        # That is a known terminal validation failure, not an ambiguous POST.
        raise
    except Exception:
        if request_context is not None:
            raise _DifyDispatchOutcomeUnknown from None
        raise


class LocalDeterministicAnswerGateway:
    """Zero-network local command processor that never claims knowledge provenance."""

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
        return LocalAssistantOutput(
            markdown=(
                "请求已安全入库。当前链路尚未取得可定位的知识引用，"
                "因此不会生成规则、阈值、公式或分数结论。"
            ),
            limitations=["知识检索接通后，可基于已审批资料和明确来源定位继续回答。"],
        )


class PostgresScoringAnswerGateway:
    """Natural-language facade over the PostgreSQL approved scoring facts."""

    _ALIASES: ClassVar[dict[str, tuple[str, ...]]] = {
        "VIVO V60": ("vivo v60", "v60"),
        "CN7C": ("cn7c",),
        "CN5C": ("cn5c",),
        "Reno15 5G": ("reno15 5g", "reno15", "reno 15"),
    }

    def __init__(
        self,
        *,
        uow_factory: FormalUnitOfWorkFactory,
        tenant_key: str,
        user_key: str,
    ) -> None:
        self._uow_factory = uow_factory
        self._tenant_key = tenant_key
        self._user_key = user_key

    async def check_ready(self) -> bool:
        try:
            async with self._uow_factory() as uow:
                principal = await uow.principals.resolve_local_principal(
                    tenant_key=self._tenant_key,
                    user_key=self._user_key,
                )
                context = await uow.scoring.load_authority_context(
                    tenant_id=principal.tenant_id,
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
            return context is not None and bool(context.measurements)
        except RepositoryError:
            return False

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del page_context, request_context
        parsed = self._parse(question)
        if parsed is None:
            return LocalAssistantOutput(
                markdown=(
                    "当前可查询 AICAM 人像大师模式后摄切换动效的最大丢帧数基础档位，"
                    "支持 VIVO V60、CN7C、CN5C 与 Reno15 5G。"
                ),
                limitations=[BASE_TIER_LIMITATION],
            )
        query_kind, subjects = parsed
        if subjects == () and query_kind in {"score", "comparison"}:
            return LocalAssistantOutput(
                markdown="请说明要查询的机型，或明确提出“对比全部机型”。",
                limitations=[BASE_TIER_LIMITATION],
            )
        async with self._uow_factory() as uow:
            principal = await uow.principals.resolve_local_principal(
                tenant_key=self._tenant_key,
                user_key=self._user_key,
            )
            selected_subjects = subjects or None
            context = await uow.scoring.load_authority_context(
                tenant_id=principal.tenant_id,
                allowed_scope_ids=principal.allowed_scope_ids,
                subjects=selected_subjects,
            )
        if context is None or not context.measurements:
            return LocalAssistantOutput(
                markdown="在当前授权范围内没有找到可定位的已批准测量事实。",
                limitations=[BASE_TIER_LIMITATION],
            )
        return LocalAssistantOutput(
            markdown="已识别评分查询，正在从权威规则与测量事实生成可复算结果。",
            limitations=[BASE_TIER_LIMITATION],
            score_request=BaseTierResultRequestV1(
                query_kind=query_kind,
                subjects=list(subjects),
            ),
        )

    @classmethod
    def _parse(cls, question: str) -> tuple[str, tuple[str, ...]] | None:
        normalized = " ".join(question.casefold().split())
        subjects = tuple(
            subject
            for subject, aliases in cls._ALIASES.items()
            if any(alias in normalized for alias in aliases)
        )
        all_requested = any(word in normalized for word in ("全部", "所有", "各机型", "四款"))
        if all_requested:
            subjects = tuple(cls._ALIASES)
        if any(word in normalized for word in ("质量", "异常", "缺失", "不可用")):
            return "quality", subjects
        if any(word in normalized for word in ("为什么", "怎么计算", "计算依据", "规则", "解释")):
            return "explanation", subjects
        if any(word in normalized for word in ("对比", "比较", "差异", "谁更")):
            return "comparison", subjects
        if any(word in normalized for word in ("分数", "评分", "多少分", "档位", "表现")):
            return "score", subjects
        return None


async def submit_formal_message_in_uow(
    uow: FormalUnitOfWork,
    *,
    principal: TrustedPrincipalRecord,
    conversation_id: UUID,
    content: str,
    page_context: ControlledPageContext | None,
    idempotency_key: str,
    now: datetime | None = None,
) -> tuple[JobRecord, MessageV1, bool]:
    """Persist one formal command inside a caller-owned transaction."""

    internal_key = (
        f"formal-message:{principal.tenant_id.hex}:{principal.user_id.hex}:{idempotency_key}"
    )
    job_id = uuid5(FORMAL_COMMAND_NAMESPACE, f"job:{internal_key}")
    user_message_id = uuid5(FORMAL_COMMAND_NAMESPACE, f"user:{internal_key}")
    assistant_message_id = uuid5(FORMAL_COMMAND_NAMESPACE, f"assistant:{internal_key}")
    accepted_event_id = uuid5(FORMAL_COMMAND_NAMESPACE, f"accepted:{internal_key}")
    request_hash = _request_hash(
        conversation_id=conversation_id,
        content=content,
        page_context=page_context,
    )
    payload: dict[str, object] = {
        "schemaVersion": "message-command.v1",
        "conversationId": str(conversation_id),
        "ownerUserId": str(principal.user_id),
        "userMessageId": str(user_message_id),
        "assistantMessageId": str(assistant_message_id),
        "requestHash": request_hash,
        "pageContext": (
            page_context.model_dump(mode="json", by_alias=True)
            if page_context is not None
            else None
        ),
    }
    accepted_at = now or datetime.now(UTC)
    conversation = await uow.conversations.get_for_owner(
        tenant_id=principal.tenant_id,
        owner_user_id=principal.user_id,
        conversation_id=conversation_id,
        allowed_scope_ids=principal.allowed_scope_ids,
    )
    enqueue = await uow.jobs.enqueue_command(
        job_id=job_id,
        tenant_id=principal.tenant_id,
        job_type=MESSAGE_JOB_TYPE,
        payload=payload,
        idempotency_key=internal_key,
        priority=0,
        available_at=accepted_at,
        max_attempts=3,
    )
    if enqueue.replayed:
        existing = await uow.conversations.get_message_for_owner(
            tenant_id=principal.tenant_id,
            owner_user_id=principal.user_id,
            conversation_id=conversation_id,
            message_id=user_message_id,
            allowed_scope_ids=principal.allowed_scope_ids,
        )
        job = await uow.jobs.get(tenant_id=principal.tenant_id, job_id=enqueue.id)
        return job, existing, True
    if conversation.status is not ConversationStatus.ACTIVE:
        raise RepositoryError(
            "INVALID_STATE_TRANSITION",
            "Archived conversations do not accept new messages.",
        )
    message = MessageV1(
        id=str(user_message_id),
        conversation_id=str(conversation_id),
        role=MessageRole.USER,
        message_type=MessageType.USER_TEXT,
        content=UserTextContentV1(text=content),
        status=MessageStatus.ACCEPTED,
        classification=conversation.classification,
        permission_scope_id=conversation.permission_scope_id,
        correlation_id=str(job_id),
        created_at=accepted_at,
    )
    persisted = await uow.conversations.append_message_for_owner(
        tenant_id=principal.tenant_id,
        owner_user_id=principal.user_id,
        message=message,
        allowed_scope_ids=principal.allowed_scope_ids,
    )
    await uow.add_outbox_event(
        event_id=accepted_event_id,
        tenant_id=principal.tenant_id,
        aggregate_type="Conversation",
        aggregate_id=conversation_id,
        event_type="conversation.message.accepted",
        payload={
            "status": "queued",
            "correlationId": str(job_id),
            "resourceRefs": [str(user_message_id), str(job_id)],
        },
    )
    job = await uow.jobs.get(tenant_id=principal.tenant_id, job_id=job_id)
    return job, persisted, False


class FormalConversationService:
    def __init__(
        self,
        uow_factory: FormalUnitOfWorkFactory,
        *,
        default_scope_name: str | None = None,
        default_classification: Classification = Classification.S1,
    ) -> None:
        self._uow_factory = uow_factory
        self._default_scope_name = default_scope_name
        self._default_classification = default_classification

    async def resolve_principal(
        self,
        *,
        tenant_key: str,
        user_key: str,
    ) -> TrustedPrincipalRecord:
        async with self._uow_factory() as uow:
            return await uow.principals.resolve_local_principal(
                tenant_key=tenant_key,
                user_key=user_key,
            )

    async def create_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        title: str,
    ) -> ConversationV1:
        scope = select_principal_scope(
            principal,
            scope_name=self._default_scope_name,
            classification=self._default_classification.value,
        )
        now = datetime.now(UTC)
        conversation = ConversationV1(
            id=str(uuid4()),
            owner_user_id=str(principal.user_id),
            title=title,
            status=ConversationStatus.ACTIVE,
            source_channel=SourceChannel.WEB,
            classification=self._default_classification,
            permission_scope_id=str(scope.id),
            row_version=0,
            created_at=now,
        )
        async with self._uow_factory() as uow:
            created = await uow.conversations.create(
                tenant_id=principal.tenant_id,
                conversation=conversation,
                allowed_scope_ids=principal.allowed_scope_ids,
            )
            await uow.commit()
            return created

    async def get_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
    ) -> ConversationV1:
        async with self._uow_factory() as uow:
            return await uow.conversations.get_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                conversation_id=conversation_id,
                allowed_scope_ids=principal.allowed_scope_ids,
            )

    async def list_conversations(
        self,
        *,
        principal: TrustedPrincipalRecord,
        limit: int,
        cursor: str | None,
    ) -> ConversationPage:
        async with self._uow_factory() as uow:
            return await uow.conversations.list_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                allowed_scope_ids=principal.allowed_scope_ids,
                limit=limit,
                cursor=cursor,
            )

    async def patch_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
        row_version: int,
        title: str | None,
        archive: bool,
    ) -> ConversationV1:
        async with self._uow_factory() as uow:
            if archive:
                updated = await uow.conversations.archive_for_owner(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_id=conversation_id,
                    expected_row_version=row_version,
                    archived_at=datetime.now(UTC),
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
            else:
                if title is None:
                    raise RepositoryError("INVALID_COMMAND", "Conversation command is invalid.")
                updated = await uow.conversations.rename_for_owner(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_id=conversation_id,
                    title=title,
                    expected_row_version=row_version,
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
            await uow.commit()
            return updated

    async def list_messages(
        self,
        *,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
        limit: int,
        cursor: str | None,
    ) -> tuple[Sequence[MessageV1], str | None]:
        async with self._uow_factory() as uow:
            return await uow.conversations.list_messages_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                conversation_id=conversation_id,
                allowed_scope_ids=principal.allowed_scope_ids,
                limit=limit,
                cursor=cursor,
            )

    async def get_scoring_result(
        self,
        *,
        principal: TrustedPrincipalRecord,
        result_id: UUID,
    ) -> BaseTierResultV1:
        async with self._uow_factory() as uow:
            return await uow.scoring.get_result_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                result_id=result_id,
                allowed_scope_ids=principal.allowed_scope_ids,
            )

    async def get_run_status_result(
        self,
        *,
        principal: TrustedPrincipalRecord,
        result_id: UUID,
    ) -> RunStatusResultV1:
        async with self._uow_factory() as uow:
            job = await uow.jobs.get(tenant_id=principal.tenant_id, job_id=result_id)
            conversation_id = _require_job_owner_and_conversation(job, principal)
            await uow.conversations.get_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                conversation_id=conversation_id,
                allowed_scope_ids=principal.allowed_scope_ids,
            )
            return _run_status_result(job, conversation_id=conversation_id)

    async def submit_message(
        self,
        *,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
        content: str,
        page_context: ControlledPageContext | None,
        idempotency_key: str,
    ) -> tuple[JobRecord, MessageV1, bool]:
        async with self._uow_factory() as uow:
            result = await submit_formal_message_in_uow(
                uow,
                principal=principal,
                conversation_id=conversation_id,
                content=content,
                page_context=page_context,
                idempotency_key=idempotency_key,
            )
            await uow.commit()
            return result

    async def get_command(
        self,
        *,
        principal: TrustedPrincipalRecord,
        job_id: UUID,
    ) -> JobRecord:
        async with self._uow_factory() as uow:
            job = await uow.jobs.get(tenant_id=principal.tenant_id, job_id=job_id)
            _require_job_owner(job, principal)
            return job

    async def list_public_events(
        self,
        *,
        principal: TrustedPrincipalRecord,
        conversation_id: UUID,
        last_event_id: UUID | None,
        limit: int,
    ) -> list[FormalPublicEvent]:
        async with self._uow_factory() as uow:
            await uow.conversations.get_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                conversation_id=conversation_id,
                allowed_scope_ids=principal.allowed_scope_ids,
            )
            events = await uow.events.list_for_conversation(
                tenant_id=principal.tenant_id,
                conversation_id=conversation_id,
                last_event_id=last_event_id,
                limit=limit,
            )
        return [_public_event(event) for event in events]


class LocalMvpDispatcher:
    def __init__(
        self,
        *,
        service: FormalConversationService,
        uow_factory: FormalUnitOfWorkFactory,
        gateway: FormalAnswerGateway,
        tenant_key: str,
        user_key: str,
        worker_id: str,
        lease_duration: timedelta = timedelta(seconds=30),
        gateway_timeout_seconds: float = 15.0,
        poll_interval_seconds: float = 0.2,
        provider_user_secret: str = "local-mvp-provider-user-derivation-secret",
    ) -> None:
        if lease_duration.total_seconds() < gateway_timeout_seconds + 5:
            raise ValueError(
                "dispatcher lease must exceed the Gateway timeout by at least 5 seconds"
            )
        self._service = service
        self._uow_factory = uow_factory
        self._gateway = gateway
        self._tenant_key = tenant_key
        self._user_key = user_key
        self._worker_id = worker_id
        self._lease_duration = lease_duration
        self._gateway_timeout_seconds = gateway_timeout_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._provider_user_secret = provider_user_secret
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run_forever(), name="local-mvp-dispatcher")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                processed = await self.run_once()
            except Exception as exc:  # pragma: no cover - defensive lifecycle boundary
                LOGGER.warning(
                    "dispatcher iteration failed: %s",
                    type(exc).__name__,
                )
                processed = False
            if not processed:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval_seconds)

    async def run_once(self) -> bool:
        try:
            principal = await self._resolve_principal()
        except RepositoryError:
            return False
        async with self._uow_factory() as uow:
            unattributed = await uow.jobs.quarantine_unattributed(
                tenant_id=principal.tenant_id,
                job_type=MESSAGE_JOB_TYPE,
            )
            exhausted = await uow.jobs.expire_exhausted(
                tenant_id=principal.tenant_id,
                job_type=MESSAGE_JOB_TYPE,
                owner_user_id=principal.user_id,
            )
            for job in exhausted:
                await self._record_exhausted_event(
                    uow=uow,
                    job=job,
                    principal=principal,
                )
            claim = await uow.jobs.claim_next(
                tenant_id=principal.tenant_id,
                worker_id=self._worker_id,
                lease_duration=self._lease_duration,
                job_type=MESSAGE_JOB_TYPE,
                owner_user_id=principal.user_id,
            )
            await uow.commit()
        if claim is not None:
            await self._process_claim(claim)
        return claim is not None or bool(exhausted) or bool(unattributed)

    async def _resolve_principal(self) -> TrustedPrincipalRecord:
        return await self._service.resolve_principal(
            tenant_key=self._tenant_key,
            user_key=self._user_key,
        )

    async def _record_exhausted_event(
        self,
        *,
        uow: FormalUnitOfWork,
        job: JobRecord,
        principal: TrustedPrincipalRecord,
    ) -> None:
        conversation_id = _safe_command_conversation_id(job, principal)
        if conversation_id is None:
            return
        try:
            await uow.conversations.get_for_owner(
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                conversation_id=conversation_id,
                allowed_scope_ids=principal.allowed_scope_ids,
            )
        except EntityNotFoundError:
            return
        await uow.add_outbox_event(
            event_id=uuid5(FORMAL_COMMAND_NAMESPACE, f"dead:{job.id}"),
            tenant_id=job.tenant_id,
            aggregate_type="Conversation",
            aggregate_id=conversation_id,
            event_type="conversation.answer.failed",
            payload={
                "status": "dead",
                "correlationId": str(job.id),
                "resourceRefs": [str(job.id)],
            },
        )

    async def _process_claim(self, claim: JobClaim) -> None:
        gateway_response_received = False
        try:
            principal = await self._resolve_principal()
            if claim.tenant_id != principal.tenant_id:
                raise RepositoryError("ENTITY_NOT_FOUND", "Resource not found.")
            command = _validated_command_payload(claim.payload)
            _require_claim_owner(command, principal)
            conversation_id = UUID(_payload_str(command, "conversationId"))
            user_message_id = UUID(_payload_str(command, "userMessageId"))
            assistant_message_id = UUID(_payload_str(command, "assistantMessageId"))
            async with self._uow_factory() as uow:
                user_message = await uow.conversations.get_message_for_owner(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_id=conversation_id,
                    message_id=user_message_id,
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
                conversation = await uow.conversations.get_for_owner(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_id=conversation_id,
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
            if not isinstance(user_message.content, UserTextContentV1):
                raise ValueError("command user message has an invalid content type")
            raw_page_context = command.get("pageContext")
            page_context = (
                ControlledPageContext.model_validate(raw_page_context)
                if raw_page_context is not None
                else None
            )
            async with self._uow_factory() as uow:
                await _append_progress_event(
                    uow=uow,
                    claim=claim,
                    conversation_id=conversation_id,
                    event_type="conversation.analysis.started",
                    stage="understanding",
                    resource_refs=[str(user_message_id), str(claim.id)],
                )
                await uow.commit()
            request_context: FormalGatewayRequestContext | None = None
            if getattr(self._gateway, "formal_orchestration", False):
                turn_ref = f"turn-{claim.id.hex}"
                provider_user = derive_provider_user(
                    conversation_id=str(conversation_id),
                    secret=self._provider_user_secret,
                )
                async with self._uow_factory() as uow:
                    provider_conversation_id = await _provider_conversation_for_gateway(
                        self._gateway,
                        uow.dify_turns,
                        tenant_id=principal.tenant_id,
                        owner_user_id=principal.user_id,
                        conversation_id=conversation_id,
                    )
                    registered_turn = await uow.dify_turns.register(
                        record=DifyTurnRecord(
                            id=claim.id,
                            tenant_id=principal.tenant_id,
                            owner_user_id=principal.user_id,
                            permission_scope_id=UUID(conversation.permission_scope_id),
                            conversation_id=conversation_id,
                            user_message_id=user_message_id,
                            assistant_message_id=assistant_message_id,
                            turn_ref=turn_ref,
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
                    if registered_turn.status != "pending":
                        raise _DifyDispatchOutcomeUnknown
                    if not await uow.dify_turns.begin_dispatch(
                        tenant_id=principal.tenant_id,
                        owner_user_id=principal.user_id,
                        conversation_id=conversation_id,
                        turn_ref=turn_ref,
                    ):
                        raise _DifyDispatchOutcomeUnknown
                    await uow.commit()
                request_context = FormalGatewayRequestContext.from_trusted_principal(
                    trace_id=str(claim.id),
                    turn_ref=turn_ref,
                    provider_user=provider_user,
                    provider_conversation_id=provider_conversation_id,
                    principal=principal,
                    conversation_id=conversation_id,
                    conversation_scope_id=UUID(conversation.permission_scope_id),
                    classification=conversation.classification.value,
                )
            async with self._uow_factory() as uow:
                await _append_progress_event(
                    uow=uow,
                    claim=claim,
                    conversation_id=conversation_id,
                    event_type="conversation.retrieval.started",
                    stage="retrieving",
                    resource_refs=[str(user_message_id), str(claim.id)],
                )
                await uow.commit()
            gateway_output = await _generate_with_dispatch_fence(
                self._gateway,
                question=user_message.content.text,
                page_context=page_context,
                request_context=request_context,
                timeout_seconds=self._gateway_timeout_seconds,
            )
            gateway_response_received = True
            async with self._uow_factory() as uow:
                await _append_progress_event(
                    uow=uow,
                    claim=claim,
                    conversation_id=conversation_id,
                    event_type="conversation.gateway.received",
                    stage="validating",
                    resource_refs=[str(user_message_id), str(claim.id)],
                )
                await uow.commit()
            validated_output = LocalAssistantOutput.model_validate(
                gateway_output.model_dump(mode="json", by_alias=True)
            )
            principal = await self._resolve_principal()
            if claim.tenant_id != principal.tenant_id:
                raise RepositoryError("ENTITY_NOT_FOUND", "Resource not found.")
            _require_claim_owner(command, principal)
            completed_event_id = uuid5(FORMAL_COMMAND_NAMESPACE, f"completed:{claim.id}")
            async with self._uow_factory() as uow:
                persisted_score_result = None
                persisted_run_status_result = None
                if validated_output.score_request is not None:
                    request = validated_output.score_request
                    persisted_score_result = await uow.scoring.create_authoritative_result(
                        tenant_id=principal.tenant_id,
                        owner_user_id=principal.user_id,
                        allowed_scope_ids=principal.allowed_scope_ids,
                        query_kind=request.query_kind,
                        subjects=tuple(request.subjects),
                    )
                    _require_result_conversation_compatibility(
                        result=persisted_score_result,
                        conversation=conversation,
                    )
                if validated_output.assistant_payload is not None:
                    if request_context is None:
                        raise RepositoryError(
                            "DIFY_ASSISTANT_PAYLOAD_INVALID",
                            "Formal orchestration context is missing.",
                        )
                    payload = validated_output.assistant_payload
                    if payload.turn_ref != request_context.turn_ref:
                        raise RepositoryError(
                            "DIFY_ASSISTANT_PAYLOAD_INVALID",
                            "Dify turn binding is invalid.",
                        )
                    if payload.result_ref is not None:
                        if payload.intent in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}:
                            raise RepositoryError(
                                "DIFY_ASSISTANT_PAYLOAD_INVALID",
                                "Knowledge output cannot bind a business result.",
                            )
                        result_id = UUID(payload.result_ref)
                        if payload.intent is QueryIntent.RUN_STATUS:
                            if not await uow.dify_turns.validate_run_status_binding(
                                tenant_id=principal.tenant_id,
                                owner_user_id=principal.user_id,
                                conversation_id=conversation_id,
                                turn_ref=request_context.turn_ref,
                                job_id=result_id,
                            ):
                                raise RepositoryError(
                                    "DIFY_ASSISTANT_PAYLOAD_INVALID",
                                    "Dify run status binding is invalid.",
                                )
                            run_job = await uow.jobs.get(
                                tenant_id=principal.tenant_id,
                                job_id=result_id,
                            )
                            run_conversation_id = _require_job_owner_and_conversation(
                                run_job, principal
                            )
                            if run_conversation_id != conversation_id:
                                raise RepositoryError(
                                    "DIFY_ASSISTANT_PAYLOAD_INVALID",
                                    "Dify run status belongs to another conversation.",
                                )
                            persisted_run_status_result = _run_status_result(
                                run_job,
                                conversation_id=run_conversation_id,
                                status_override=(
                                    MessageCommandStatus.SUCCEEDED
                                    if run_job.id == claim.id
                                    else None
                                ),
                            )
                            validated_output = validated_output.model_copy(
                                update={
                                    "assistant_payload": _authoritative_run_status_payload(
                                        payload=payload,
                                        result=persisted_run_status_result,
                                    )
                                }
                            )
                        else:
                            capability = _capability_for_intent(payload.intent)
                            if not await uow.dify_turns.validate_result_binding(
                                tenant_id=principal.tenant_id,
                                owner_user_id=principal.user_id,
                                conversation_id=conversation_id,
                                turn_ref=request_context.turn_ref,
                                source_capability=capability,
                                query_intent=payload.intent.value,
                                result_id=result_id,
                            ):
                                raise RepositoryError(
                                    "DIFY_ASSISTANT_PAYLOAD_INVALID",
                                    "Dify result binding is invalid.",
                                )
                            persisted_score_result = await uow.scoring.get_result_for_owner(
                                tenant_id=principal.tenant_id,
                                owner_user_id=principal.user_id,
                                result_id=result_id,
                                allowed_scope_ids=principal.allowed_scope_ids,
                            )
                            _require_result_conversation_compatibility(
                                result=persisted_score_result,
                                conversation=conversation,
                            )
                            validated_output = validated_output.model_copy(
                                update={
                                    "assistant_payload": _authoritative_business_payload(
                                        payload=payload,
                                        result=persisted_score_result,
                                        command_id=str(claim.id),
                                    )
                                }
                            )
                    if validated_output.provider_trace is None:
                        raise RepositoryError(
                            "DIFY_ASSISTANT_PAYLOAD_INVALID",
                            "Dify provider trace is missing.",
                        )
                    if validated_output.provider_trace.task_id is None:
                        raise RepositoryError(
                            "DIFY_PROVIDER_TASK_REQUIRED",
                            "Dify formal output has no workflow task identifier.",
                        )
                if validated_output.advisor_projection is not None and (
                    request_context is None
                    or validated_output.advisor_projection.turn_ref != request_context.turn_ref
                ):
                    raise RepositoryError(
                        "ADVISOR_TURN_BINDING_INVALID",
                        "Advisor turn binding is invalid.",
                    )
                assistant_content = AssistantAnswerContentV1(
                    markdown=(
                        _render_scoring_markdown(persisted_score_result)
                        if persisted_score_result is not None
                        else (
                            _render_run_status_markdown(persisted_run_status_result)
                            if persisted_run_status_result is not None
                            else _trusted_formal_markdown(validated_output)
                        )
                    ),
                    limitations=(
                        [BASE_TIER_LIMITATION]
                        if persisted_score_result is not None
                        else validated_output.limitations
                    ),
                    score_result_ids=(
                        [persisted_score_result.result_id]
                        if persisted_score_result is not None
                        else []
                    ),
                    run_status_result_ids=(
                        [persisted_run_status_result.result_id]
                        if persisted_run_status_result is not None
                        else []
                    ),
                    citations=validated_output.citations,
                    assistant_payload=validated_output.assistant_payload,
                    provider_trace=(
                        None
                        if validated_output.advisor_projection is not None
                        else validated_output.provider_trace
                    ),
                    analysis_summary=_public_analysis_summary(
                        output=validated_output,
                        score_result=persisted_score_result,
                        run_status_result=persisted_run_status_result,
                    ),
                    advisor_projection=validated_output.advisor_projection,
                )
                assistant = MessageV1(
                    id=str(assistant_message_id),
                    conversation_id=str(conversation_id),
                    role=MessageRole.ASSISTANT,
                    message_type=MessageType.ASSISTANT_ANSWER,
                    content=assistant_content,
                    status=MessageStatus.ACCEPTED,
                    classification=conversation.classification,
                    permission_scope_id=conversation.permission_scope_id,
                    correlation_id=str(claim.id),
                    created_at=datetime.now(UTC),
                )
                progress = _progress_from_analysis_summary(assistant_content.analysis_summary)
                if progress is not None:
                    await _append_progress_event(
                        uow=uow,
                        claim=claim,
                        conversation_id=conversation_id,
                        event_type="conversation.answer.composing",
                        stage="composing",
                        resource_refs=[str(assistant_message_id), str(claim.id)],
                        progress=progress,
                    )
                await uow.commit()
            async with self._uow_factory() as uow:
                await uow.conversations.append_message_for_owner(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    message=assistant,
                    allowed_scope_ids=principal.allowed_scope_ids,
                )
                if (
                    (
                        validated_output.assistant_payload is not None
                        or validated_output.advisor_projection is not None
                    )
                    and validated_output.provider_trace is not None
                    and request_context is not None
                ):
                    provider_task_id = validated_output.provider_trace.task_id
                    if provider_task_id is None:
                        raise RepositoryError(
                            "DIFY_PROVIDER_TASK_REQUIRED",
                            "Dify formal output has no workflow task identifier.",
                        )
                    await uow.dify_turns.complete(
                        tenant_id=principal.tenant_id,
                        owner_user_id=principal.user_id,
                        conversation_id=conversation_id,
                        turn_ref=request_context.turn_ref,
                        provider_conversation_id=validated_output.provider_trace.conversation_id,
                        provider_message_id=validated_output.provider_trace.message_id,
                        provider_task_id=provider_task_id,
                    )
                await uow.add_outbox_event(
                    event_id=completed_event_id,
                    tenant_id=principal.tenant_id,
                    aggregate_type="Conversation",
                    aggregate_id=conversation_id,
                    event_type="conversation.answer.completed",
                    payload={
                        "status": "succeeded",
                        "correlationId": str(claim.id),
                        "resourceRefs": [
                            str(assistant_message_id),
                            str(claim.id),
                            *(
                                [persisted_score_result.result_id]
                                if persisted_score_result is not None
                                else []
                            ),
                            *(
                                [persisted_run_status_result.result_id]
                                if persisted_run_status_result is not None
                                else []
                            ),
                        ],
                    },
                )
                await uow.jobs.finish(
                    tenant_id=principal.tenant_id,
                    job_id=claim.id,
                    worker_id=claim.lease_owner,
                    lease_token=claim.lease_token,
                    expected_attempt=claim.attempt,
                    succeeded=True,
                )
                await uow.commit()
        except _DifyDispatchOutcomeUnknown:
            await self._finish_dispatch_outcome_unknown(claim)
        except (
            DomainError,
            ValidationError,
            ValueError,
            RepositoryError,
            TimeoutError,
            ModelOutputRejected,
        ) as exc:
            LOGGER.warning(
                "formal dispatcher known failure: %s (%s)",
                type(exc).__name__,
                getattr(exc, "code", "unclassified"),
            )
            await self._fail_claim(
                claim,
                error_code=_safe_failure_code(
                    exc,
                    gateway_response_received=gateway_response_received,
                ),
            )
        except Exception:
            LOGGER.warning("formal dispatcher unexpected local failure")
            # The provider-call boundary already fences ambiguous POST outcomes.
            # Everything here is classified only by the trusted local phase.
            await self._fail_claim(
                claim,
                error_code=_unexpected_terminal_failure_code(gateway_response_received),
            )

    async def _fail_claim(self, claim: JobClaim, *, error_code: str) -> None:
        safe_error_code = sanitize_fixed_formal_error_code(
            error_code,
            fallback="COMMAND_PROCESSING_FAILED",
        )
        try:
            try:
                principal = await self._resolve_principal()
            except RepositoryError:
                principal = None
            conversation_id = (
                _safe_claim_conversation_id(claim, principal) if principal is not None else None
            )
            async with self._uow_factory() as uow:
                if conversation_id is not None and principal is not None:
                    try:
                        await uow.conversations.get_for_owner(
                            tenant_id=principal.tenant_id,
                            owner_user_id=principal.user_id,
                            conversation_id=conversation_id,
                            allowed_scope_ids=principal.allowed_scope_ids,
                        )
                    except EntityNotFoundError:
                        conversation_id = None
                if conversation_id is not None and principal is not None:
                    if getattr(self._gateway, "formal_orchestration", False):
                        await uow.dify_turns.fail(
                            tenant_id=principal.tenant_id,
                            owner_user_id=principal.user_id,
                            conversation_id=conversation_id,
                            turn_ref=f"turn-{claim.id.hex}",
                        )
                    await self._record_failed_event(
                        uow=uow,
                        claim=claim,
                        conversation_id=conversation_id,
                    )
                await uow.jobs.finish(
                    tenant_id=claim.tenant_id,
                    job_id=claim.id,
                    worker_id=claim.lease_owner,
                    lease_token=claim.lease_token,
                    expected_attempt=claim.attempt,
                    succeeded=False,
                    error_code=safe_error_code,
                )
                await uow.commit()
        except (ConcurrentUpdateError, RepositoryError, ValueError):
            # An expired/fenced claim is intentionally left for PostgreSQL recovery.
            return

    async def _finish_dispatch_outcome_unknown(self, claim: JobClaim) -> None:
        """Stop automatic replay without rewriting the durable Dify turn outcome."""

        try:
            try:
                principal = await self._resolve_principal()
            except RepositoryError:
                principal = None
            conversation_id = (
                _safe_claim_conversation_id(claim, principal) if principal is not None else None
            )
            async with self._uow_factory() as uow:
                if conversation_id is not None and principal is not None:
                    try:
                        await uow.conversations.get_for_owner(
                            tenant_id=principal.tenant_id,
                            owner_user_id=principal.user_id,
                            conversation_id=conversation_id,
                            allowed_scope_ids=principal.allowed_scope_ids,
                        )
                    except EntityNotFoundError:
                        conversation_id = None
                if conversation_id is not None:
                    await uow.add_outbox_event(
                        event_id=uuid5(
                            FORMAL_COMMAND_NAMESPACE,
                            f"dispatch-outcome-unknown:{claim.id}",
                        ),
                        tenant_id=claim.tenant_id,
                        aggregate_type="Conversation",
                        aggregate_id=conversation_id,
                        event_type="conversation.answer.failed",
                        payload={
                            "status": "dead",
                            "correlationId": str(claim.id),
                            "resourceRefs": [str(claim.id)],
                        },
                    )
                await uow.jobs.finish_dispatch_outcome_unknown(
                    tenant_id=claim.tenant_id,
                    job_id=claim.id,
                    worker_id=claim.lease_owner,
                    lease_token=claim.lease_token,
                    expected_attempt=claim.attempt,
                )
                await uow.commit()
        except (ConcurrentUpdateError, RepositoryError, ValueError):
            # A fenced claim remains owned by PostgreSQL recovery; never replay the POST.
            return

    async def _record_failed_event(
        self,
        *,
        uow: FormalUnitOfWork,
        claim: JobClaim,
        conversation_id: UUID,
    ) -> None:
        await uow.add_outbox_event(
            event_id=uuid5(
                FORMAL_COMMAND_NAMESPACE,
                f"failed:{claim.id}:{claim.attempt}",
            ),
            tenant_id=claim.tenant_id,
            aggregate_type="Conversation",
            aggregate_id=conversation_id,
            event_type="conversation.answer.failed",
            payload={
                "status": "failed",
                "correlationId": str(claim.id),
                "resourceRefs": [str(claim.id)],
            },
        )


def command_status(job: JobRecord) -> MessageCommandStatus:
    try:
        return MessageCommandStatus(job.status)
    except ValueError as exc:
        raise RepositoryError("JOB_STATE_INVALID", "Job state is invalid.") from exc


def _require_job_owner_and_conversation(job: JobRecord, principal: TrustedPrincipalRecord) -> UUID:
    if job.payload.get("ownerUserId") != str(principal.user_id):
        raise EntityNotFoundError
    raw_conversation_id = job.payload.get("conversationId")
    if not isinstance(raw_conversation_id, str):
        raise EntityNotFoundError
    try:
        return UUID(raw_conversation_id)
    except ValueError:
        raise EntityNotFoundError from None


def _run_status_result(
    job: JobRecord,
    *,
    conversation_id: UUID,
    status_override: MessageCommandStatus | None = None,
) -> RunStatusResultV1:
    return RunStatusResultV1(
        result_id=str(job.id),
        command_id=str(job.id),
        conversation_id=str(conversation_id),
        status=status_override or command_status(job),
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        error_code=job.error_code,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _render_run_status_markdown(result: RunStatusResultV1) -> str:
    labels = {
        MessageCommandStatus.QUEUED: "等待处理",
        MessageCommandStatus.RUNNING: "正在处理",
        MessageCommandStatus.SUCCEEDED: "处理完成",
        MessageCommandStatus.FAILED: "处理失败",
        MessageCommandStatus.DEAD: "已停止重试",
        MessageCommandStatus.CANCELLED: "已取消",
    }
    return "\n".join(
        [
            "## 结论",
            f"当前命令状态为 **{labels[result.status]}**。",
            "",
            "## 事实依据",
            f"- 系统事实：服务端已记录执行次数 {result.attempt}/{result.max_attempts}。",
            f"- 系统事实：最近更新时间为 {result.updated_at.isoformat()}。",
            "",
            "## 业务解读",
            "该状态来自 PostgreSQL 持久任务记录，不是模型对运行情况的猜测。",
            "",
            "## 建议",
            "如状态仍在处理中，可继续等待；失败时请保留请求标识后重试。",
            "",
            "## 适用边界",
            "本回答仅说明当前绑定任务的持久化运行状态。",
        ]
    )


def _render_scoring_markdown(result: BaseTierResultV1) -> str:
    lines = ["## 结论", f"{result.title}的权威结果如下。", "", "## 事实依据"]
    for item in result.items:
        if item.availability is ScoreAvailability.AVAILABLE:
            lines.append(
                f"- 系统事实：**{item.subject} · {item.run_label}** 最大丢帧数 "
                f"{item.maximum_dropped_frames}，基础档位 **{item.base_tier_score}/100**"
            )
        else:
            lines.append(
                f"- 系统事实：**{item.subject} · {item.run_label}** 最大丢帧数 "
                f"{item.maximum_dropped_frames}，超出已批准档位，暂不可评分"
            )
    lines.extend(["", "## 业务解读"])
    if result.query_kind == "explanation":
        lines.append("批准规则为 0/1→100，2→90，3→80，4→70；其它值不插值、不外推。")
    elif result.query_kind == "quality":
        unavailable = sum(
            item.availability is ScoreAvailability.SCORE_UNAVAILABLE for item in result.items
        )
        lines.append(f"当前有 {unavailable} 条测量超出已批准基础档位范围，需要补充规则或复核。")
    else:
        lines.append("结果用于比较已批准基础档位，不代表完整 KEI、KEP 或最终评分。")
    lines.extend(
        [
            "",
            "## 建议",
            "优先复核暂不可评分项，并在需要完整评分时补齐尚未具备的测量变量。",
            "",
            "## 适用边界",
            f"> {BASE_TIER_LIMITATION}。",
        ]
    )
    return "\n".join(lines)


def _trusted_formal_markdown(output: LocalAssistantOutput) -> str:
    """Keep free Provider prose only for cited, successful knowledge answers."""

    payload = output.assistant_payload
    if payload is None:
        return output.markdown
    if payload.status is AssistantPayloadStatus.OK:
        if payload.intent in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}:
            return output.markdown
        raise RepositoryError(
            "DIFY_ASSISTANT_PAYLOAD_INVALID",
            "Successful business output has no bound result snapshot.",
        )
    return controlled_formal_markdown(payload.intent, payload.status)


def _public_analysis_summary(
    *,
    output: LocalAssistantOutput,
    score_result: BaseTierResultV1 | None,
    run_status_result: RunStatusResultV1 | None,
) -> PublicAnalysisSummaryV1 | None:
    payload = output.assistant_payload
    if payload is None and score_result is not None:
        intent = {
            "score": QueryIntent.SCORE_OVERVIEW,
            "comparison": QueryIntent.COMPARISON,
            "explanation": QueryIntent.SCORE_EXPLAIN,
            "quality": QueryIntent.DATA_QUALITY,
        }[score_result.query_kind]
        return PublicAnalysisSummaryV1(
            intent=intent,
            outcome=AssistantPayloadStatus.OK,
            basis="postgresql_scoring_facts",
            capability=_capability_for_intent(intent),
            verification="result_snapshot_validated",
            evidence_count=len(score_result.evidence),
            result_ref=score_result.result_id,
        )
    if payload is None:
        return None
    capability = (
        None
        if payload.intent in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}
        else _capability_for_intent(payload.intent)
    )
    if score_result is not None:
        return PublicAnalysisSummaryV1(
            intent=payload.intent,
            outcome=payload.status,
            basis="postgresql_scoring_facts",
            capability=capability,
            verification="result_snapshot_validated",
            evidence_count=len(score_result.evidence),
            result_ref=score_result.result_id,
        )
    if run_status_result is not None:
        return PublicAnalysisSummaryV1(
            intent=payload.intent,
            outcome=payload.status,
            basis="postgresql_run_status",
            capability="context_read",
            verification="result_snapshot_validated",
            result_ref=run_status_result.result_id,
        )
    if (
        payload.intent is QueryIntent.GENERAL_QA
        and payload.status is AssistantPayloadStatus.OK
        and payload.ui_view is UiView.TEXT
        and payload.result_ref is None
        and payload.context_updates.is_empty()
        and output.markdown == META_HELP_ANSWER
        and not output.citations
    ):
        # This is fixed application-owned help copy, not a knowledge assertion.
        # Omitting an analysis summary avoids mislabeling it as either RAG
        # evidence or a failed controlled-status result.
        return None
    if output.citations:
        return PublicAnalysisSummaryV1(
            intent=payload.intent,
            outcome=payload.status,
            basis="approved_knowledge",
            verification="citation_validated",
            citation_count=len(output.citations),
        )
    return PublicAnalysisSummaryV1(
        intent=payload.intent,
        outcome=payload.status,
        basis="controlled_status",
        capability=capability,
        verification="status_validated",
    )


def _progress_from_analysis_summary(
    summary: PublicAnalysisSummaryV1 | None,
) -> FormalProgressContext | None:
    if summary is None:
        return None
    return FormalProgressContext(
        stage="composing",
        intent=summary.intent,
        capability=summary.capability,
        basis=summary.basis,
        result_ref=summary.result_ref,
        citation_count=summary.citation_count,
        evidence_count=summary.evidence_count,
    )


def _authoritative_business_payload(
    *, payload: AssistantPayload, result: BaseTierResultV1, command_id: str
) -> AssistantPayload:
    """Replace every Provider-controlled business navigation fact with PG facts."""

    view = {
        QueryIntent.RUN_ANALYZE: UiView.QUALITY_SUMMARY,
        QueryIntent.RUN_STATUS: UiView.RUN_STATUS,
        QueryIntent.SCORE_OVERVIEW: UiView.SCORE_OVERVIEW,
        QueryIntent.SCORE_DETAIL: UiView.SCORE_DETAIL,
        QueryIntent.COMPARISON: UiView.COMPARISON_CHART,
        QueryIntent.SCORE_EXPLAIN: UiView.SCORE_DETAIL,
        QueryIntent.DATA_QUALITY: UiView.QUALITY_SUMMARY,
        QueryIntent.REPORT_DRAFT: UiView.REPORT_DRAFT,
    }[payload.intent]
    return AssistantPayload(
        turn_ref=payload.turn_ref,
        intent=payload.intent,
        status=AssistantPayloadStatus.OK,
        ui_view=view,
        result_ref=result.result_id,
        context_updates=ContextUpdates(
            active_run_ref=command_id,
            selected_score_result_id=result.result_id,
            selected_view=view,
            rule_version_ref=result.rule_version,
        ),
    )


def _authoritative_run_status_payload(
    *, payload: AssistantPayload, result: RunStatusResultV1
) -> AssistantPayload:
    return AssistantPayload(
        turn_ref=payload.turn_ref,
        intent=QueryIntent.RUN_STATUS,
        status=AssistantPayloadStatus.OK,
        ui_view=UiView.RUN_STATUS,
        result_ref=result.result_id,
        context_updates=ContextUpdates(
            active_run_ref=result.command_id,
            selected_view=UiView.RUN_STATUS,
        ),
    )


def _capability_for_intent(intent: QueryIntent) -> str:
    return {
        QueryIntent.RUN_ANALYZE: "run_analyze",
        QueryIntent.RUN_STATUS: "context_read",
        QueryIntent.SCORE_OVERVIEW: "score_query",
        QueryIntent.SCORE_DETAIL: "score_query",
        QueryIntent.COMPARISON: "comparison_query",
        QueryIntent.SCORE_EXPLAIN: "score_explain",
        QueryIntent.DATA_QUALITY: "quality_query",
        QueryIntent.REPORT_DRAFT: "report_facts",
    }[intent]


def _require_result_conversation_compatibility(
    *,
    result: BaseTierResultV1,
    conversation: ConversationV1,
) -> None:
    rank = {"S1": 1, "S2": 2, "S3": 3, "S4": 4}
    if (
        result.permission_scope_id != conversation.permission_scope_id
        or rank[result.classification] > rank[conversation.classification.value]
    ):
        raise RepositoryError(
            "SCORING_RESULT_SCOPE_MISMATCH",
            "Scoring result cannot be displayed in this conversation.",
        )


def command_message_ids(job: JobRecord) -> tuple[str, str]:
    payload = _validated_command_payload(job.payload)
    return _payload_str(payload, "userMessageId"), _payload_str(payload, "assistantMessageId")


def _request_hash(
    *,
    conversation_id: UUID,
    content: str,
    page_context: ControlledPageContext | None,
) -> str:
    value = {
        "conversationId": str(conversation_id),
        "content": content,
        "pageContext": (
            page_context.model_dump(mode="json", by_alias=True)
            if page_context is not None
            else None
        ),
    }
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validated_command_payload(payload: dict[str, object]) -> dict[str, str | object | None]:
    allowed = {
        "schemaVersion",
        "conversationId",
        "ownerUserId",
        "userMessageId",
        "assistantMessageId",
        "requestHash",
        "pageContext",
    }
    if set(payload) != allowed or payload.get("schemaVersion") != "message-command.v1":
        raise ValueError("message command payload is invalid")
    result: dict[str, str | object | None] = dict(payload)
    for key in (
        "conversationId",
        "ownerUserId",
        "userMessageId",
        "assistantMessageId",
    ):
        value = result.get(key)
        if not isinstance(value, str):
            raise ValueError("message command reference is invalid")
        UUID(value)
    request_hash = result.get("requestHash")
    if (
        not isinstance(request_hash, str)
        or len(request_hash) != 64
        or any(char not in "0123456789abcdef" for char in request_hash)
    ):
        raise ValueError("message command hash is invalid")
    return result


def _require_job_owner(job: JobRecord, principal: TrustedPrincipalRecord) -> None:
    payload = _validated_command_payload(job.payload)
    if payload["ownerUserId"] != str(principal.user_id):
        raise RepositoryError("ENTITY_NOT_FOUND", "Resource not found or not accessible.")


def _payload_str(payload: dict[str, str | object | None], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError("message command reference is invalid")
    return value


def _require_claim_owner(
    command: dict[str, str | object | None], principal: TrustedPrincipalRecord
) -> None:
    if command["ownerUserId"] != str(principal.user_id):
        raise ValueError("message command owner is invalid")


def _safe_command_conversation_id(
    job: JobRecord,
    principal: TrustedPrincipalRecord,
) -> UUID | None:
    if job.job_type != MESSAGE_JOB_TYPE or job.tenant_id != principal.tenant_id:
        return None
    try:
        command = _validated_command_payload(job.payload)
        _require_claim_owner(command, principal)
        return UUID(_payload_str(command, "conversationId"))
    except (ValueError, TypeError):
        return None


def _safe_claim_conversation_id(
    claim: JobClaim,
    principal: TrustedPrincipalRecord,
) -> UUID | None:
    if claim.job_type != MESSAGE_JOB_TYPE or claim.tenant_id != principal.tenant_id:
        return None
    try:
        command = _validated_command_payload(claim.payload)
        _require_claim_owner(command, principal)
        return UUID(_payload_str(command, "conversationId"))
    except (ValueError, TypeError):
        return None


async def _append_progress_event(
    *,
    uow: FormalUnitOfWork,
    claim: JobClaim,
    conversation_id: UUID,
    event_type: str,
    stage: Literal["understanding", "retrieving", "validating", "composing"],
    resource_refs: list[str],
    progress: FormalProgressContext | None = None,
) -> None:
    controlled_progress = (
        FormalProgressContext(stage=stage)
        if progress is None
        else progress.model_copy(update={"stage": stage})
    )
    controlled_progress = FormalProgressContext.model_validate(
        controlled_progress.model_dump(mode="json", by_alias=True)
    )
    await uow.add_outbox_event(
        event_id=uuid5(
            FORMAL_COMMAND_NAMESPACE,
            f"progress:{claim.id}:{claim.attempt}:{stage}",
        ),
        tenant_id=claim.tenant_id,
        aggregate_type="Conversation",
        aggregate_id=conversation_id,
        event_type=event_type,
        payload={
            "status": "running",
            "correlationId": str(claim.id),
            "resourceRefs": resource_refs,
            "progress": controlled_progress.model_dump(mode="json", by_alias=True),
        },
    )


def _public_event(record: PublicEventRecord) -> FormalPublicEvent:
    status = record.payload.get("status")
    correlation_id = record.payload.get("correlationId")
    resource_refs = record.payload.get("resourceRefs")
    raw_progress = record.payload.get("progress")
    if (
        not isinstance(status, str)
        or not isinstance(correlation_id, str)
        or not isinstance(resource_refs, list)
        or not all(isinstance(item, str) for item in resource_refs)
    ):
        raise RepositoryError("EVENT_PAYLOAD_INVALID", "Public event is invalid.")
    return FormalPublicEvent(
        event_id=str(record.id),
        event_type=record.event_type,
        occurred_at=record.created_at,
        correlation_id=correlation_id,
        status=status,
        resource_refs=resource_refs,
        progress=(
            FormalProgressContext.model_validate(raw_progress) if raw_progress is not None else None
        ),
    )


def _safe_failure_code(
    exc: Exception,
    *,
    gateway_response_received: bool = False,
) -> str:
    if isinstance(exc, DomainError):
        return sanitize_fixed_formal_error_code(
            exc.code,
            fallback=_unexpected_terminal_failure_code(gateway_response_received),
            allowed_codes=FORMAL_PROVIDER_ERROR_CODES,
        )
    if isinstance(exc, TimeoutError):
        return "PROVIDER_TIMEOUT"
    if isinstance(exc, ValidationError):
        return "OUTPUT_VALIDATION_FAILED"
    if isinstance(exc, ModelOutputRejected):
        return "ADVISOR_MODEL_OUTPUT_REJECTED"
    if isinstance(exc, RepositoryError):
        return sanitize_fixed_formal_error_code(
            exc.code,
            fallback=_unexpected_terminal_failure_code(gateway_response_received),
            allowed_codes=FORMAL_REPOSITORY_ERROR_CODES,
        )
    return "COMMAND_PROCESSING_FAILED"


def _is_dify_dispatch_outcome_unknown(exc: DomainError) -> bool:
    return exc.code in _DIFY_DISPATCH_OUTCOME_UNKNOWN_CODES


def _unexpected_terminal_failure_code(gateway_response_received: bool) -> str:
    return "OUTPUT_PROCESSING_FAILED" if gateway_response_received else "COMMAND_PROCESSING_FAILED"

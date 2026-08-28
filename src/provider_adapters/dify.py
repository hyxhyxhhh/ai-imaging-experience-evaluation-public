"""Explicit uncleaned-test Dify Chatflow adapter with bounded provider I/O."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, cast

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from contracts.models import (
    AnswerStatus,
    AssistantAnswer,
    Citation,
    CitationDataStatus,
    Intent,
    ParsedQuery,
)
from contracts.orchestration import (
    ASSISTANT_PAYLOAD_VERSION,
    AssistantPayload,
    AssistantPayloadStatus,
    ControlledPageContext,
    DifyFormalAnswerEnvelope,
    QueryIntent,
)
from imaging_domain.business import BusinessResultRepository
from imaging_domain.errors import DomainError, ProviderNotConfiguredError
from imaging_domain.meta_help import is_meta_help_question

DIFY_CHATFLOW_API_BASE_URL = "https://dify-service.example.com/v1"
DIFY_CHATFLOW_MODE = "advanced-chat"
DIFY_TEST_PROVIDER_NAME = "DifyTest"
DIFY_ORCHESTRATION_PROVIDER_NAME = "DifyOrchestration"
DIFY_TEST_USER = "web-demo-demo-user"
DIFY_UNCLEANED_STATUS = "uncleaned_test"
DIFY_FORMAL_KNOWLEDGE_STATUS = "department_approved"
DIFY_LOCATION_NOTE = "平台检索定位，不是原始文档正式定位"
DIFY_HISTORY_LIMIT = 20
DIFY_HISTORY_MAX_ATTEMPTS = 3

LOGGER = logging.getLogger("imaging_demo.dify")
_SAFE_EVENT_TYPE = re.compile(r"[^A-Za-z0-9_.-]")
_FORMAL_STREAM_DIAGNOSTIC_CODES = {
    "AssistantPayloadMissing": "DIFY_FORMAL_ASSISTANT_PAYLOAD_MISSING",
    "DuplicateWorkflowFinished": "DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE",
    "FormalAnswerEnvelopeShape": "DIFY_FORMAL_ENVELOPE_SHAPE_INVALID",
    "FormalAnswerEnvelopeValidation": "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
    "FormalAnswerJson": "DIFY_FORMAL_ANSWER_JSON_INVALID",
    "FormalAnswerOutputShape": "DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
    "TaskIdMissing": "DIFY_FORMAL_TASK_ID_MISSING",
    "WorkflowDataShape": "DIFY_FORMAL_WORKFLOW_DATA_INVALID",
    "WorkflowOutputsShape": "DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID",
}
_REASONING_BLOCK = re.compile(
    r"<think(?:\s[^>]*)?>.*?</think\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_REASONING_BLOCK = re.compile(
    r"<think(?:\s[^>]*)?>.*\Z",
    flags=re.IGNORECASE | re.DOTALL,
)
_STRAY_REASONING_END_TAG = re.compile(r"</think\s*>", flags=re.IGNORECASE)
_OPAQUE_PROVIDER_USER = re.compile(r"^dify-user-[a-f0-9]{32}$")


@dataclass(frozen=True, slots=True)
class DifyStreamLimits:
    max_response_bytes: int = 2_000_000
    max_buffered_bytes: int = 256_000
    max_line_bytes: int = 256_000
    max_event_bytes: int = 256_000
    max_events: int = 1_000
    max_citations: int = 20
    max_answer_chars: int = 8_000
    max_history_response_bytes: int = 512_000
    history_poll_budget_seconds: float = 2.0
    history_poll_interval_seconds: float = 0.1
    max_assistant_payload_bytes: int = 12_000

    def __post_init__(self) -> None:
        for name in (
            "max_response_bytes",
            "max_buffered_bytes",
            "max_line_bytes",
            "max_event_bytes",
            "max_events",
            "max_citations",
            "max_answer_chars",
            "max_history_response_bytes",
            "history_poll_budget_seconds",
            "history_poll_interval_seconds",
            "max_assistant_payload_bytes",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

        if self.history_poll_budget_seconds > 2.0:
            raise ValueError("history_poll_budget_seconds cannot exceed 2 seconds")


# Dify includes full retrieval inputs and outputs in one ``node_finished`` SSE event.
# Four approved chunks from the live enterprise Dataset have exceeded 1 MiB before
# the knowledge model starts.  Permit one private event to use up to half of the
# bounded 8 MiB formal response while the public envelope remains capped at 12 KiB.
# Non-formal profiles retain the smaller historical limits above.
DIFY_FORMAL_STREAM_LIMITS = DifyStreamLimits(
    max_response_bytes=8_000_000,
    max_buffered_bytes=4_000_000,
    max_line_bytes=4_000_000,
    max_event_bytes=4_000_000,
)


class _RetrieverResource(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    dataset_id: str = Field(min_length=1, max_length=128)
    document_id: str = Field(min_length=1, max_length=128)
    document_name: str = Field(min_length=1, max_length=250)
    segment_id: str = Field(min_length=1, max_length=128)


_RESOURCES_ADAPTER = TypeAdapter(list[_RetrieverResource])


@dataclass(frozen=True, slots=True)
class DifyStreamResult:
    answer: str
    conversation_id: str
    message_id: str
    resources: list[_RetrieverResource]
    assistant_payload: AssistantPayload | None = None
    public_answer: str | None = None
    task_id: str | None = None


@dataclass(frozen=True, slots=True)
class _DifyHistoryLookup:
    matched: bool
    resources: list[_RetrieverResource]


@dataclass(slots=True)
class _DifyStreamState:
    answer: str = ""
    conversation_id: str | None = None
    message_id: str | None = None
    resources: list[_RetrieverResource] = field(default_factory=list)
    ended: bool = False
    event_count: int = 0
    response_bytes: int = 0
    assistant_payload: AssistantPayload | None = None
    public_answer: str | None = None
    workflow_finished_seen: bool = False
    task_id: str | None = None


@dataclass(slots=True)
class _DifySseFrameState:
    line_buffer: bytearray = field(default_factory=bytearray)
    event_buffer: bytearray = field(default_factory=bytearray)
    has_data_line: bool = False
    skip_lf_after_cr: bool = False


def build_dify_knowledge_id(*, dataset_id: str, document_id: str, segment_id: str) -> str:
    return f"dify:{dataset_id}:{document_id}:{segment_id}"


def build_dify_source_locator(*, document_id: str, segment_id: str) -> str:
    return f"document_id={document_id}; segment_id={segment_id}；{DIFY_LOCATION_NOTE}"


def strip_dify_reasoning(answer: str) -> str:
    """Remove provider reasoning markup before any answer can leave the adapter."""

    without_complete_blocks = _REASONING_BLOCK.sub("", answer)
    without_unclosed_block = _UNCLOSED_REASONING_BLOCK.sub("", without_complete_blocks)
    return _STRAY_REASONING_END_TAG.sub("", without_unclosed_block).strip()


class DifySseConsumer:
    """Consumes Dify SSE without retaining thoughts or raw provider payloads."""

    def __init__(
        self,
        limits: DifyStreamLimits,
        *,
        require_assistant_payload: bool = False,
        formal_answer_envelope: bool = False,
        require_task_id: bool = False,
    ) -> None:
        self._limits = limits
        self._require_assistant_payload = require_assistant_payload
        self._formal_answer_envelope = formal_answer_envelope
        self._require_task_id = require_task_id
        if formal_answer_envelope and not require_assistant_payload:
            raise ValueError("formal_answer_envelope requires assistant payload validation")

    async def consume(self, chunks: AsyncIterator[bytes]) -> DifyStreamResult:
        state = _DifyStreamState()
        frame = _DifySseFrameState()

        async for chunk in chunks:
            state.response_bytes += len(chunk)
            if state.response_bytes > self._limits.max_response_bytes:
                self._raise_limit("responseBytes")
            self._consume_chunk(chunk=chunk, frame=frame, state=state)
            if self._is_complete(state):
                break

        if not state.ended:
            if frame.line_buffer:
                self._consume_line(bytes(frame.line_buffer), frame, state)
                frame.line_buffer.clear()
            if frame.has_data_line and not self._is_complete(state):
                self._dispatch_event(frame, state)

        if not state.ended or state.conversation_id is None or state.message_id is None:
            raise DomainError(
                code="DIFY_STREAM_INCOMPLETE",
                message="Dify 流式回答未正常结束。",
                status_code=502,
                retryable=False,
                diagnostic_exception_type="DifyStreamIncompleteError",
            )
        if self._require_assistant_payload and state.assistant_payload is None:
            raise self._invalid_stream("AssistantPayloadMissing")
        if self._require_task_id and state.task_id is None:
            raise self._invalid_stream("TaskIdMissing")
        return DifyStreamResult(
            answer=state.answer,
            conversation_id=state.conversation_id,
            message_id=state.message_id,
            resources=state.resources,
            assistant_payload=state.assistant_payload,
            public_answer=state.public_answer,
            task_id=state.task_id,
        )

    def _consume_chunk(
        self,
        *,
        chunk: bytes,
        frame: _DifySseFrameState,
        state: _DifyStreamState,
    ) -> None:
        for byte in chunk:
            if frame.skip_lf_after_cr:
                frame.skip_lf_after_cr = False
                if byte == 0x0A:
                    continue
            if byte in {0x0A, 0x0D}:
                self._consume_line(bytes(frame.line_buffer), frame, state)
                frame.line_buffer.clear()
                frame.skip_lf_after_cr = byte == 0x0D
                if self._is_complete(state):
                    return
                continue
            frame.line_buffer.append(byte)
            if len(frame.line_buffer) > self._limits.max_line_bytes:
                self._raise_limit("lineBytes")
            if len(frame.line_buffer) + len(frame.event_buffer) > self._limits.max_buffered_bytes:
                self._raise_limit("bufferedBytes")

    def _consume_line(
        self,
        line: bytes,
        frame: _DifySseFrameState,
        state: _DifyStreamState,
    ) -> None:
        if not line:
            if frame.has_data_line:
                self._dispatch_event(frame, state)
            return
        if not line.startswith(b"data:"):
            return
        value = line[5:]
        if value.startswith(b" "):
            value = value[1:]
        separator_bytes = 1 if frame.has_data_line else 0
        if len(frame.event_buffer) + separator_bytes + len(value) > self._limits.max_event_bytes:
            self._raise_limit("eventBytes")
        if separator_bytes:
            frame.event_buffer.extend(b"\n")
        frame.event_buffer.extend(value)
        frame.has_data_line = True

    def _dispatch_event(
        self,
        frame: _DifySseFrameState,
        state: _DifyStreamState,
    ) -> None:
        try:
            raw_data = bytes(frame.event_buffer).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise self._invalid_stream("InvalidUtf8") from exc
        frame.event_buffer.clear()
        frame.has_data_line = False
        self._consume_event(raw_data, state)

    def _consume_event(self, raw_data: str, state: _DifyStreamState) -> None:
        state.event_count += 1
        if state.event_count > self._limits.max_events:
            self._raise_limit("eventCount")

        try:
            payload = json.loads(raw_data)
        except json.JSONDecodeError as exc:
            raise self._invalid_stream("MalformedJson") from exc
        if not isinstance(payload, dict):
            raise self._invalid_stream("EventShape")

        event_type = payload.get("event")
        if not isinstance(event_type, str) or not event_type:
            raise self._invalid_stream("EventType")
        task_id = payload.get("task_id")
        if task_id is not None:
            if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
                raise self._invalid_stream("TaskId")
            if state.task_id is not None and state.task_id != task_id:
                raise self._invalid_stream("TaskIdMismatch")
            state.task_id = task_id

        if event_type in {"agent_message", "message"}:
            if self._formal_answer_envelope:
                self._read_answer(payload)
                return
            state.answer += self._read_answer(payload)
            self._check_answer_length(state.answer)
            return
        if event_type == "message_replace":
            if self._formal_answer_envelope:
                self._read_answer(payload)
                return
            state.answer = self._read_answer(payload)
            self._check_answer_length(state.answer)
            return
        if event_type == "message_end":
            self._consume_message_end(payload, state)
            return
        if event_type == "workflow_finished":
            self._consume_workflow_finished(payload, state)
            return
        if event_type == "error":
            raise DomainError(
                code="DIFY_STREAM_ERROR",
                message="Dify 流式回答失败。",
                status_code=502,
                retryable=False,
                diagnostic_exception_type="DifyStreamErrorEvent",
            )
        if event_type in {
            "ping",
            "agent_thought",
            "message_file",
            "tts_message",
            "tts_message_end",
            "workflow_started",
            "node_started",
            "node_finished",
        }:
            return

        safe_type = _SAFE_EVENT_TYPE.sub("_", event_type)[:80] or "unknown"
        LOGGER.warning(
            json.dumps(
                {
                    "event": "dify.unknown_event",
                    "provider": DIFY_TEST_PROVIDER_NAME,
                    "eventType": safe_type,
                },
                sort_keys=True,
            )
        )

    def _read_answer(self, payload: dict[str, Any]) -> str:
        answer = payload.get("answer")
        if not isinstance(answer, str):
            raise self._invalid_stream("AnswerShape")
        return answer

    def _consume_message_end(self, payload: dict[str, Any], state: _DifyStreamState) -> None:
        if state.ended:
            raise self._invalid_stream("DuplicateMessageEnd")
        conversation_id = payload.get("conversation_id")
        message_id = payload.get("message_id")
        if not isinstance(conversation_id, str) or not conversation_id:
            raise self._invalid_stream("ConversationId")
        if not isinstance(message_id, str) or not message_id:
            raise self._invalid_stream("MessageId")

        metadata = payload.get("metadata", {})
        if not isinstance(metadata, dict):
            raise self._invalid_stream("MetadataShape")
        resources_raw = metadata.get("retriever_resources", [])
        if not isinstance(resources_raw, list):
            raise self._invalid_stream("RetrieverResourcesShape")
        if len(resources_raw) > self._limits.max_citations:
            self._raise_limit("citationCount")
        try:
            resources = _RESOURCES_ADAPTER.validate_python(resources_raw)
        except ValidationError as exc:
            raise self._invalid_stream("RetrieverResource") from exc

        state.conversation_id = conversation_id
        state.message_id = message_id
        state.resources = resources
        state.ended = True

    def _consume_workflow_finished(self, payload: dict[str, Any], state: _DifyStreamState) -> None:
        if not self._require_assistant_payload:
            return
        if state.workflow_finished_seen:
            raise self._invalid_stream("DuplicateWorkflowFinished")
        state.workflow_finished_seen = True
        data = payload.get("data")
        if not isinstance(data, dict):
            raise self._invalid_stream("WorkflowDataShape")
        outputs = data.get("outputs")
        if not isinstance(outputs, dict):
            raise self._invalid_stream("WorkflowOutputsShape")
        if self._formal_answer_envelope:
            if set(outputs) != {"answer"} or not isinstance(outputs.get("answer"), str):
                # Only shape metadata is emitted. Provider answer text and
                # workflow values remain outside application logs.
                LOGGER.error(
                    "DIFY_FORMAL_OUTPUT_SHAPE keys=%s types=%s",
                    ",".join(sorted(str(key) for key in outputs)),
                    ",".join(
                        f"{key}:{type(value).__name__}"
                        for key, value in sorted(outputs.items())
                        if isinstance(key, str)
                    ),
                )
                raise self._invalid_stream("FormalAnswerOutputShape")
            raw_envelope = cast(str, outputs["answer"])
            if len(raw_envelope.encode("utf-8")) > self._limits.max_assistant_payload_bytes:
                self._raise_limit("assistantPayloadBytes")
            try:
                parsed_envelope = json.loads(raw_envelope)
            except json.JSONDecodeError as exc:
                raise self._invalid_stream("FormalAnswerJson") from exc
            if not isinstance(parsed_envelope, dict):
                raise self._invalid_stream("FormalAnswerEnvelopeShape")
            try:
                envelope = DifyFormalAnswerEnvelope.model_validate(parsed_envelope)
            except ValidationError as exc:
                raise self._invalid_stream("FormalAnswerEnvelopeValidation") from exc
            state.assistant_payload = envelope.assistant_payload
            state.public_answer = envelope.public_answer
            return

        raw_assistant_payload = outputs.get("assistant_payload")
        if not isinstance(raw_assistant_payload, dict):
            raise self._invalid_stream("AssistantPayloadShape")
        if (
            len(
                json.dumps(
                    raw_assistant_payload,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            > self._limits.max_assistant_payload_bytes
        ):
            self._raise_limit("assistantPayloadBytes")
        try:
            state.assistant_payload = AssistantPayload.model_validate(raw_assistant_payload)
        except ValidationError as exc:
            raise self._invalid_stream("AssistantPayloadValidation") from exc

    def _is_complete(self, state: _DifyStreamState) -> bool:
        return state.ended and (
            not self._require_assistant_payload or state.assistant_payload is not None
        )

    def _check_answer_length(self, answer: str) -> None:
        if len(answer) > self._limits.max_answer_chars:
            self._raise_limit("answerChars")

    def _invalid_stream(self, reason: str) -> DomainError:
        code = (
            _FORMAL_STREAM_DIAGNOSTIC_CODES.get(reason, "DIFY_STREAM_INVALID")
            if self._formal_answer_envelope
            else "DIFY_STREAM_INVALID"
        )
        return DomainError(
            code=code,
            message="Dify 流式响应格式无效。",
            status_code=502,
            retryable=False,
            details={"reason": reason},
            diagnostic_exception_type="DifyStreamValidationError",
        )

    @staticmethod
    def _raise_limit(limit: str) -> None:
        # The limit name is safe operational metadata.  Provider payloads and
        # answer text remain outside logs.
        LOGGER.warning("DIFY_STREAM_LIMIT_EXCEEDED limit=%s", limit)
        raise DomainError(
            code="DIFY_STREAM_LIMIT_EXCEEDED",
            message="Dify 流式响应超过安全限制。",
            status_code=502,
            retryable=False,
            details={"limit": limit},
            diagnostic_exception_type="DifyStreamLimitError",
        )


class DifyTestCitationRegistry:
    """Stateless validator for uncleaned Dify test citations."""

    def __init__(self, *, expected_dataset_id: str, expected_knowledge_version: str) -> None:
        self._expected_dataset_id = expected_dataset_id
        self._expected_knowledge_version = expected_knowledge_version

    def validate(self, *, knowledge_version: str, citation: Citation) -> bool:
        dataset_id = citation.provider_dataset_id
        document_id = citation.provider_document_id
        segment_id = citation.provider_segment_id
        if not dataset_id or not document_id or not segment_id:
            return False
        expected_id = build_dify_knowledge_id(
            dataset_id=dataset_id,
            document_id=document_id,
            segment_id=segment_id,
        )
        expected_locator = build_dify_source_locator(
            document_id=document_id,
            segment_id=segment_id,
        )
        return bool(
            knowledge_version == self._expected_knowledge_version
            and dataset_id == self._expected_dataset_id
            and citation.knowledge_id == expected_id
            and citation.source_locator == expected_locator
            and citation.title == f"测试命中（未清洗）：{citation.source_file}"
            and citation.rule_version is None
            and citation.data_status is CitationDataStatus.UNVERIFIED
            and citation.source_hash is None
        )


class DifyApiAdapter:
    """Confirmed Dify Chatflow streaming contract, enabled only by dify_test profile."""

    provider_name = DIFY_TEST_PROVIDER_NAME

    def __init__(
        self,
        *,
        api_base_url: str,
        api_key: str,
        expected_dataset_id: str,
        knowledge_status: str,
        limits: DifyStreamLimits | None = None,
        client: httpx.AsyncClient | None = None,
        orchestration_mode: bool = False,
        result_repository: BusinessResultRepository | None = None,
        expected_knowledge_version: str | None = None,
        formal_mode: bool = False,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._api_key = api_key
        self._expected_dataset_id = expected_dataset_id
        self._knowledge_status = knowledge_status
        self._limits = limits or (DIFY_FORMAL_STREAM_LIMITS if formal_mode else DifyStreamLimits())
        self._client = client
        self._orchestration_mode = orchestration_mode
        self._result_repository = result_repository
        self._expected_knowledge_version = expected_knowledge_version
        self._formal_mode = formal_mode
        self.provider_name = (
            DIFY_ORCHESTRATION_PROVIDER_NAME if orchestration_mode else DIFY_TEST_PROVIDER_NAME
        )
        self.configured = bool(
            self._api_base_url == DIFY_CHATFLOW_API_BASE_URL
            and self._api_key
            and self._expected_dataset_id
            and self._knowledge_status
            == (DIFY_FORMAL_KNOWLEDGE_STATUS if formal_mode else DIFY_UNCLEANED_STATUS)
            and (
                formal_mode
                or not orchestration_mode
                or (result_repository is not None and expected_knowledge_version is not None)
            )
        )

    async def request_formal_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> DifyStreamResult:
        """Return only bounded, schema-validated public fields for the formal dispatcher."""

        self._ensure_configured()
        if not self._formal_mode or not self._orchestration_mode:
            raise DomainError(
                code="PROVIDER_CONTEXT_INVALID",
                message="Dify formal orchestration profile is not enabled.",
                status_code=502,
            )
        if _OPAQUE_PROVIDER_USER.fullmatch(provider_user) is None:
            raise DomainError(
                code="PROVIDER_CONTEXT_INVALID",
                message="Provider user context is invalid.",
                status_code=502,
            )
        context_json = json.dumps(
            page_context.model_dump(mode="json", by_alias=True),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        query_envelope = (
            "[CONTROLLED_CONTEXT]\n"
            f"contractVersion={ASSISTANT_PAYLOAD_VERSION}\n"
            f"turnRef={turn_ref}\n"
            f"pageContext={context_json}\n"
            "[/CONTROLLED_CONTEXT]\n"
            "[USER_QUERY]\n"
            f"{question}\n"
            "[/USER_QUERY]"
        )
        if len(query_envelope.encode("utf-8")) > 12_000:
            raise DomainError(
                code="DIFY_QUERY_ENVELOPE_TOO_LARGE",
                message="Dify request exceeds the formal limit.",
                status_code=422,
            )
        is_meta_help = is_meta_help_question(question)
        result = await self._request_stream(
            query=query_envelope,
            inputs={},
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
            require_assistant_payload=True,
            formal_answer_envelope=True,
            allow_formal_history_resources=not is_meta_help,
        )
        for resource in result.resources:
            if resource.dataset_id != self._expected_dataset_id:
                raise DomainError(
                    code="DIFY_DATASET_MISMATCH",
                    message="Dify returned a citation outside the approved Dataset.",
                    status_code=502,
                )
        if is_meta_help:
            # Dify can echo conversation-scoped retriever metadata in
            # message_end even when the current, explicitly routed meta/help
            # turn did not execute retrieval.  It is not evidence for the
            # controlled fixed answer and must never escape as a citation.
            result = replace(result, resources=[])
        return replace(result, answer=strip_dify_reasoning(result.answer))

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        self._ensure_configured()
        if self._orchestration_mode:
            raise DomainError(
                code="PROVIDER_CONTEXT_INVALID",
                message="Provider 调用路径与当前 profile 不一致。",
                status_code=502,
                diagnostic_exception_type="DifyProfileContextError",
            )
        if provider_user != DIFY_TEST_USER:
            raise DomainError(
                code="PROVIDER_CONTEXT_INVALID",
                message="Provider 用户上下文无效。",
                status_code=502,
                retryable=False,
                diagnostic_exception_type="DifyUserContextError",
            )
        if parsed_query.intent is Intent.UNSUPPORTED:
            return self._unsupported_answer(
                parsed_query=parsed_query,
                trace_id=trace_id,
                provider_conversation_id=provider_conversation_id,
            )

        result = await self._request_stream(
            query=parsed_query.query,
            inputs={},
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
            require_assistant_payload=False,
        )

        citations = self._map_citations(result.resources)
        status, answer_text, selected_citations = self._classify_answer(
            parsed_query=parsed_query,
            provider_answer=result.answer,
            citations=citations,
        )
        return AssistantAnswer(
            status=status,
            answer=answer_text,
            citations=selected_citations,
            knowledge_version=parsed_query.knowledge_version,
            provider=self.provider_name,
            provider_conversation_id=result.conversation_id,
            provider_message_id=result.message_id,
            limitations=[
                "未清洗知识库：测试命中不等于正式规则。",
                "非正式结论；不能用于评分、审批或报告发布。",
                f"来源定位仅为{DIFY_LOCATION_NOTE}。",
                "前端取消只取消本地 HTTP 请求，未实现 Dify 停止生成接口。",
            ],
            trace_id=trace_id,
            demo_mode=True,
        )

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        self._ensure_configured()
        if not self._orchestration_mode or _OPAQUE_PROVIDER_USER.fullmatch(provider_user) is None:
            raise DomainError(
                code="PROVIDER_CONTEXT_INVALID",
                message="Provider 用户上下文无效。",
                status_code=502,
                diagnostic_exception_type="DifyUserContextError",
            )
        context_json = json.dumps(
            page_context.model_dump(mode="json", by_alias=True),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        result = await self._request_stream(
            query=question,
            inputs={
                "client_contract_version": ASSISTANT_PAYLOAD_VERSION,
                "page_context_json": context_json,
                "turn_ref": turn_ref,
            },
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
            require_assistant_payload=True,
        )
        assistant_payload = result.assistant_payload
        repository = self._result_repository
        if (
            assistant_payload is None
            or repository is None
            or not repository.validates_payload(
                owner_ref=provider_user,
                expected_turn_ref=turn_ref,
                payload=assistant_payload,
            )
        ):
            raise DomainError(
                code="DIFY_ASSISTANT_PAYLOAD_INVALID",
                message="Dify 结构化输出未通过结果绑定校验。",
                status_code=502,
                details={"reason": "ResultBinding"},
                diagnostic_exception_type="DifyAssistantPayloadBindingError",
            )
        citations = self._map_citations(result.resources)
        if assistant_payload.status is AssistantPayloadStatus.OK:
            answer_status = AnswerStatus.UNVERIFIED if citations else AnswerStatus.SUCCESS
        else:
            answer_status = AnswerStatus.INSUFFICIENT
        answer_text = strip_dify_reasoning(result.answer) or "受控编排已返回结构化结果。"
        return AssistantAnswer(
            status=answer_status,
            answer=answer_text,
            citations=citations,
            knowledge_version=cast(str, self._expected_knowledge_version),
            provider=self.provider_name,
            provider_conversation_id=result.conversation_id,
            provider_message_id=result.message_id,
            limitations=[
                "Dify 仅返回结果引用；完整类型化结果由 FastAPI 提供。",
                "当前结果仓库为进程内实现，服务重启后清空。",
            ],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=assistant_payload,
        )

    async def _request_stream(
        self,
        *,
        query: str,
        inputs: dict[str, object],
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        require_assistant_payload: bool,
        formal_answer_envelope: bool = False,
        allow_formal_history_resources: bool = True,
    ) -> DifyStreamResult:
        payload: dict[str, object] = {
            "inputs": inputs,
            "query": query,
            "response_mode": "streaming",
            "user": provider_user,
            "auto_generate_name": False,
        }
        if provider_conversation_id is not None:
            payload["conversation_id"] = provider_conversation_id
        try:
            async with self._borrow_client() as client:
                async with client.stream(
                    "POST",
                    "chat-messages",
                    json=payload,
                    headers=self._headers(trace_id=trace_id),
                ) as response:
                    if response.status_code != 200:
                        raise DomainError(
                            code="DIFY_HTTP_ERROR",
                            message="Dify 测试服务请求失败。",
                            status_code=502,
                            details={"statusCode": response.status_code},
                            diagnostic_exception_type="DifyHttpStatusError",
                        )
                    if not self._uses_identity_content_encoding(response):
                        raise DomainError(
                            code="DIFY_CONTENT_ENCODING_UNSUPPORTED",
                            message="Dify 返回了不支持的压缩响应。",
                            status_code=502,
                            diagnostic_exception_type="DifyContentEncodingError",
                        )
                    result = await DifySseConsumer(
                        self._limits,
                        require_assistant_payload=require_assistant_payload,
                        formal_answer_envelope=formal_answer_envelope,
                        require_task_id=formal_answer_envelope,
                    ).consume(response.aiter_raw())
                self._validate_provider_conversation(
                    expected_conversation_id=provider_conversation_id,
                    actual_conversation_id=result.conversation_id,
                )
                resources = result.resources
                formal_history_required = bool(
                    formal_answer_envelope
                    and allow_formal_history_resources
                    and result.assistant_payload is not None
                    and result.assistant_payload.intent
                    in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}
                    and result.assistant_payload.status
                    in {AssistantPayloadStatus.OK, AssistantPayloadStatus.CONFLICT}
                )
                if not resources and (not formal_answer_envelope or formal_history_required):
                    resources = await self._poll_history_resources(
                        client=client,
                        conversation_id=result.conversation_id,
                        message_id=result.message_id,
                        provider_user=provider_user,
                        trace_id=trace_id,
                    )
                return replace(result, resources=resources)
        except DomainError:
            raise
        except httpx.HTTPError as exc:
            raise DomainError(
                code="DIFY_NETWORK_ERROR",
                message="Dify 测试服务网络请求失败。",
                status_code=502,
                diagnostic_exception_type=type(exc).__name__,
            ) from exc

    @staticmethod
    def _validate_provider_conversation(
        *,
        expected_conversation_id: str | None,
        actual_conversation_id: str,
    ) -> None:
        if (
            expected_conversation_id is not None
            and actual_conversation_id != expected_conversation_id
        ):
            raise DomainError(
                code="DIFY_CONVERSATION_MISMATCH",
                message="Dify 返回了不一致的会话上下文。",
                status_code=502,
                retryable=False,
                diagnostic_exception_type="DifyConversationMismatchError",
            )

    async def _poll_history_resources(
        self,
        *,
        client: httpx.AsyncClient,
        conversation_id: str,
        message_id: str,
        provider_user: str,
        trace_id: str,
    ) -> list[_RetrieverResource]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._limits.history_poll_budget_seconds
        for attempt in range(DIFY_HISTORY_MAX_ATTEMPTS):
            remaining = deadline - loop.time()
            if remaining <= 0:
                return []
            try:
                async with asyncio.timeout(remaining):
                    lookup = await self._read_history_resources_once(
                        client=client,
                        conversation_id=conversation_id,
                        message_id=message_id,
                        provider_user=provider_user,
                        trace_id=trace_id,
                    )
            except TimeoutError as exc:
                raise self._history_error(
                    code="DIFY_HISTORY_TIMEOUT",
                    message="Dify 历史消息查询超时。",
                    exception_type="DifyHistoryTimeoutError",
                ) from exc
            except httpx.HTTPError as exc:
                raise self._history_error(
                    code="DIFY_HISTORY_NETWORK_ERROR",
                    message="Dify 历史消息查询失败。",
                    exception_type=type(exc).__name__,
                ) from exc

            if lookup.matched:
                return lookup.resources
            if attempt == DIFY_HISTORY_MAX_ATTEMPTS - 1:
                break
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(self._limits.history_poll_interval_seconds, remaining))
        return []

    async def _read_history_resources_once(
        self,
        *,
        client: httpx.AsyncClient,
        conversation_id: str,
        message_id: str,
        provider_user: str,
        trace_id: str,
    ) -> _DifyHistoryLookup:
        async with client.stream(
            "GET",
            "messages",
            params={
                "conversation_id": conversation_id,
                "user": provider_user,
                "limit": str(DIFY_HISTORY_LIMIT),
            },
            headers=self._headers(trace_id=trace_id),
        ) as response:
            if response.status_code != 200:
                raise self._history_error(
                    code="DIFY_HISTORY_HTTP_ERROR",
                    message="Dify 历史消息查询失败。",
                    exception_type="DifyHistoryHttpStatusError",
                    details={"statusCode": response.status_code},
                )
            if not self._uses_identity_content_encoding(response):
                raise self._history_error(
                    code="DIFY_HISTORY_CONTENT_ENCODING_UNSUPPORTED",
                    message="Dify 历史消息返回了不支持的压缩响应。",
                    exception_type="DifyHistoryContentEncodingError",
                )
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > self._limits.max_history_response_bytes:
                    raise self._history_error(
                        code="DIFY_HISTORY_LIMIT_EXCEEDED",
                        message="Dify 历史消息响应超过安全限制。",
                        exception_type="DifyHistoryLimitError",
                        details={"limit": "responseBytes"},
                    )
                body.extend(chunk)

        try:
            payload = cast(object, json.loads(body))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise self._history_invalid("MalformedJson") from exc
        finally:
            body.clear()
        return self._extract_history_resources(
            payload=payload,
            conversation_id=conversation_id,
            message_id=message_id,
        )

    def _extract_history_resources(
        self,
        *,
        payload: object,
        conversation_id: str,
        message_id: str,
    ) -> _DifyHistoryLookup:
        if not isinstance(payload, dict):
            raise self._history_invalid("ResponseShape")
        records = payload.get("data")
        if not isinstance(records, list) or len(records) > DIFY_HISTORY_LIMIT:
            raise self._history_invalid("MessageListShape")

        exact_record: dict[str, object] | None = None
        for raw_record in records:
            if not isinstance(raw_record, dict):
                raise self._history_invalid("MessageShape")
            record_id = raw_record.get("id")
            record_conversation_id = raw_record.get("conversation_id")
            if (
                not isinstance(record_id, str)
                or not record_id
                or not isinstance(record_conversation_id, str)
                or not record_conversation_id
            ):
                raise self._history_invalid("MessageIdentity")
            if record_id == message_id and record_conversation_id == conversation_id:
                if exact_record is not None:
                    raise self._history_invalid("DuplicateExactMessage")
                exact_record = raw_record

        if exact_record is None:
            return _DifyHistoryLookup(matched=False, resources=[])

        resources_raw = exact_record.get("retriever_resources", [])
        if not isinstance(resources_raw, list):
            raise self._history_invalid("RetrieverResourcesShape")
        if len(resources_raw) > self._limits.max_citations:
            raise self._history_error(
                code="DIFY_HISTORY_LIMIT_EXCEEDED",
                message="Dify 历史消息响应超过安全限制。",
                exception_type="DifyHistoryLimitError",
                details={"limit": "citationCount"},
            )
        try:
            resources = _RESOURCES_ADAPTER.validate_python(resources_raw)
        except ValidationError as exc:
            raise self._history_invalid("RetrieverResource") from exc
        return _DifyHistoryLookup(matched=True, resources=resources)

    @staticmethod
    def _history_invalid(reason: str) -> DomainError:
        return DifyApiAdapter._history_error(
            code="DIFY_HISTORY_INVALID",
            message="Dify 历史消息响应格式无效。",
            exception_type="DifyHistoryValidationError",
            details={"reason": reason},
        )

    @staticmethod
    def _history_error(
        *,
        code: str,
        message: str,
        exception_type: str,
        details: dict[str, object] | None = None,
    ) -> DomainError:
        return DomainError(
            code=code,
            message=message,
            status_code=502,
            retryable=False,
            details=details or {},
            diagnostic_exception_type=exception_type,
        )

    async def check_ready(self) -> bool:
        if not self.configured:
            return False
        try:
            async with self._borrow_client() as client:
                info = await self._read_bounded_json(client=client, path="info")
                if not isinstance(info, dict) or info.get("mode") != DIFY_CHATFLOW_MODE:
                    return False
                parameters = await self._read_bounded_json(
                    client=client,
                    path="parameters",
                )
        except httpx.HTTPError:
            return False
        if not isinstance(parameters, dict):
            return False
        retriever_resource = parameters.get("retriever_resource")
        user_input_form = parameters.get("user_input_form")
        return bool(
            isinstance(retriever_resource, dict)
            and retriever_resource.get("enabled") is True
            and isinstance(user_input_form, list)
            and self._input_contract_ready(user_input_form)
        )

    def _input_contract_ready(self, user_input_form: list[object]) -> bool:
        if not self._orchestration_mode:
            return not user_input_form
        if self._formal_mode:
            # The verified enterprise Chatflow Start node exposes only sys.* variables.
            # Formal context therefore travels in a server-generated query envelope.
            return not user_input_form
        variables: set[str] = set()
        for field_value in user_input_form:
            if not isinstance(field_value, dict) or len(field_value) != 1:
                return False
            definition = next(iter(field_value.values()))
            if not isinstance(definition, dict):
                return False
            variable = definition.get("variable")
            if not isinstance(variable, str):
                return False
            variables.add(variable)
        return variables == {
            "client_contract_version",
            "page_context_json",
            "turn_ref",
        }

    async def _read_bounded_json(
        self,
        *,
        client: httpx.AsyncClient,
        path: str,
    ) -> object | None:
        async with client.stream("GET", path, headers=self._headers()) as response:
            if response.status_code != 200 or not self._uses_identity_content_encoding(response):
                return None
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > self._limits.max_event_bytes:
                    return None
                body.extend(chunk)
        try:
            return cast(object, json.loads(body))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _map_citations(self, resources: list[_RetrieverResource]) -> list[Citation]:
        seen: set[tuple[str, str, str]] = set()
        citations: list[Citation] = []
        for resource in resources:
            if resource.dataset_id != self._expected_dataset_id:
                raise DomainError(
                    code="DIFY_DATASET_MISMATCH",
                    message="Dify 返回了未授权知识库引用。",
                    status_code=502,
                    retryable=False,
                    diagnostic_exception_type="DifyDatasetMismatchError",
                )
            stable_key = (
                resource.dataset_id,
                resource.document_id,
                resource.segment_id,
            )
            if stable_key in seen:
                continue
            seen.add(stable_key)
            citations.append(
                Citation(
                    knowledge_id=build_dify_knowledge_id(
                        dataset_id=resource.dataset_id,
                        document_id=resource.document_id,
                        segment_id=resource.segment_id,
                    ),
                    title=f"测试命中（未清洗）：{resource.document_name}",
                    source_file=resource.document_name,
                    source_locator=build_dify_source_locator(
                        document_id=resource.document_id,
                        segment_id=resource.segment_id,
                    ),
                    rule_version=None,
                    data_status=CitationDataStatus.UNVERIFIED,
                    source_hash=None,
                    provider_dataset_id=resource.dataset_id,
                    provider_document_id=resource.document_id,
                    provider_segment_id=resource.segment_id,
                )
            )
        return citations

    @staticmethod
    def _classify_answer(
        *,
        parsed_query: ParsedQuery,
        provider_answer: str,
        citations: list[Citation],
    ) -> tuple[AnswerStatus, str, list[Citation]]:
        query = parsed_query.query.casefold()
        formal_terms = (
            "正式阈值",
            "具体阈值",
            "正式分数",
            "具体正式",
            "多少分",
            "得分",
            "权重",
            "公式",
        )
        if any(term in query for term in formal_terms):
            return (
                AnswerStatus.INSUFFICIENT,
                "资料不足：未清洗 Dify 测试知识不能提供正式阈值、权重、公式或分数。",
                [],
            )
        if not citations:
            return (
                AnswerStatus.INSUFFICIENT,
                "资料不足：未清洗 Dify 测试知识库未返回可验证的检索命中。",
                [],
            )
        if "冲突" in query or "两个版本" in query:
            if len(citations) < 2:
                return (
                    AnswerStatus.INSUFFICIENT,
                    "资料不足：没有两个不同的检索片段，不能形成冲突证据。",
                    [],
                )
            return (
                AnswerStatus.CONFLICT,
                "未清洗 Dify 测试命中多个不同片段，当前不提供唯一结论。",
                citations,
            )
        answer_text = (
            strip_dify_reasoning(provider_answer) or "未清洗 Dify 测试知识库返回了检索命中。"
        )
        return AnswerStatus.UNVERIFIED, answer_text, citations

    def _unsupported_answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
    ) -> AssistantAnswer:
        return AssistantAnswer(
            status=AnswerStatus.UNSUPPORTED,
            answer="当前对话不能发布正式报告、修改规则或执行审批。",
            citations=[],
            knowledge_version=parsed_query.knowledge_version,
            provider=self.provider_name,
            provider_conversation_id=provider_conversation_id,
            provider_message_id=None,
            limitations=[
                "未调用 Dify；该动作需要专业页面、权限校验和人工审批。",
                "非正式结论；不能用于评分、审批或报告发布。",
            ],
            trace_id=trace_id,
            demo_mode=True,
        )

    def _ensure_configured(self) -> None:
        if not self.configured:
            raise ProviderNotConfiguredError(self.provider_name)

    def _headers(self, *, trace_id: str | None = None) -> dict[str, str]:
        headers = {
            "Accept-Encoding": "identity",
            "Authorization": f"Bearer {self._api_key}",
        }
        if trace_id is not None:
            headers["X-Trace-Id"] = trace_id
        return headers

    @staticmethod
    def _uses_identity_content_encoding(response: httpx.Response) -> bool:
        content_encoding = response.headers.get("Content-Encoding", "").strip().casefold()
        return not content_encoding or content_encoding == "identity"

    @asynccontextmanager
    async def _borrow_client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:
            yield self._client
            return
        timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
        async with httpx.AsyncClient(
            base_url=self._api_base_url,
            timeout=timeout,
            follow_redirects=False,
        ) as client:
            yield client

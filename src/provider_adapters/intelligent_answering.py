"""Strict HTTP adapters for TASK-011D intelligent answering providers."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import ip_address
from typing import cast
from urllib.parse import unquote, urlsplit

import httpx
from pydantic import ValidationError

from contracts.intelligent_answering import (
    AdvisorDraft,
    AdvisorModelInput,
    AdvisorySourceType,
    EvidenceLocator,
    EvidenceLocatorKind,
    ExternalSearchRequest,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from contracts.intelligent_answering_providers import (
    ControlledKnowledgeRequest,
    ControlledKnowledgeResponse,
    ControlledPublicSearchRequest,
    ControlledPublicSearchResponse,
)
from imaging_domain.errors import DomainError
from imaging_domain.intelligent_answering import EvidenceCandidate, GatewayResult

_DIFY_ADVISOR_INPUT_KEY = "advisor_model_input_json"
_DIFY_ADVISOR_QUERY = "Produce advisor-draft.v1 from the validated advisor model input."
_DIFY_ADVISOR_USER = "task011d-advisor"
_PRIVATE_REASONING_RE = re.compile(r"(?is)<think(?:\s[^>]*)?>|</think\s*>|agent_thought")
_MODEL_FORBIDDEN_STRING_RE = re.compile(r"(?i)https?://")
_MODEL_FORBIDDEN_KEYS = frozenset(
    {
        "locator",
        "sourceref",
        "fingerprint",
        "cursor",
        "collectionref",
        "resultref",
        "url",
        "providerdatasetid",
        "providerdocumentid",
        "providersegmentid",
    }
)
_DIFY_KNOWN_PASSIVE_EVENTS = frozenset(
    {
        "ping",
        "workflow_started",
        "node_started",
        "node_finished",
        "message",
        "agent_message",
    }
)
_DIFY_MESSAGE_EVENTS = frozenset({"message", "agent_message", "message_replace", "message_end"})
_DIFY_WORKFLOW_EVENTS = frozenset({"workflow_started", "workflow_finished"})


class DifyAdvisorResponseMode(StrEnum):
    STREAMING = "streaming"
    BLOCKING = "blocking"


@dataclass(frozen=True, slots=True)
class ProviderHttpLimits:
    max_response_bytes: int = 256_000
    max_sse_line_bytes: int = 64_000
    max_sse_event_bytes: int = 128_000
    max_sse_events: int = 500
    timeout_seconds: float = 8.0

    def __post_init__(self) -> None:
        if not 1_024 <= self.max_response_bytes <= 2_000_000:
            raise ValueError("provider response byte limit is outside the safe range")
        if not 256 <= self.max_sse_line_bytes <= self.max_response_bytes:
            raise ValueError("provider SSE line limit is outside the safe range")
        if not self.max_sse_line_bytes <= self.max_sse_event_bytes <= self.max_response_bytes:
            raise ValueError("provider SSE event limit is outside the safe range")
        if not 1 <= self.max_sse_events <= 2_000:
            raise ValueError("provider SSE event count is outside the safe range")
        if not math.isfinite(self.timeout_seconds) or not 0 < self.timeout_seconds <= 120:
            raise ValueError("provider timeout is outside the safe range")


@dataclass(frozen=True, slots=True)
class DifyAdvisorDraftResult:
    draft: AdvisorDraft
    task_id: str
    message_id: str
    conversation_id: str


class IntelligentAnswerProviderError(DomainError):
    def __init__(self, code: str, message: str = "Intelligent answer provider failed.") -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=502,
            retryable=False,
            diagnostic_exception_type="IntelligentAnswerProviderError",
        )


class ControlledKnowledgeHttpGateway:
    """Retrieve approved segments through one repository-owned HTTPS contract."""

    def __init__(
        self,
        *,
        endpoint: str,
        api_token: str,
        dataset_id: str,
        client: httpx.AsyncClient | None = None,
        limits: ProviderHttpLimits | None = None,
    ) -> None:
        self._endpoint = _validated_https_endpoint(endpoint)
        self._api_token = _validated_token(api_token)
        self._dataset_id = dataset_id
        ControlledKnowledgeRequest(
            query="contract-check",
            query_sha256=hashlib.sha256(b"contract-check").hexdigest(),
            dataset_id=dataset_id,
        )
        self._client = client
        _validate_client_policy(client)
        self._limits = limits or ProviderHttpLimits()

    async def retrieve(self, query: IntelligentAnswerQuery) -> GatewayResult:
        user_query = query.user_query
        normalized = " ".join(user_query.split())
        request = ControlledKnowledgeRequest(
            query=normalized,
            query_sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            dataset_id=self._dataset_id,
        )
        payload = await _post_json(
            endpoint=self._endpoint,
            api_token=self._api_token,
            request_payload=request.model_dump(mode="json", by_alias=True),
            client=self._client,
            limits=self._limits,
            code_prefix="CONTROLLED_KNOWLEDGE",
        )
        try:
            response = ControlledKnowledgeResponse.model_validate(payload)
        except ValidationError as exc:
            raise IntelligentAnswerProviderError("CONTROLLED_KNOWLEDGE_RESPONSE_INVALID") from exc
        if (
            response.query_sha256 != request.query_sha256
            or response.dataset_id != request.dataset_id
        ):
            raise IntelligentAnswerProviderError("CONTROLLED_KNOWLEDGE_BINDING_INVALID")
        candidates = tuple(
            EvidenceCandidate(
                source_type=AdvisorySourceType.APPROVED_KNOWLEDGE,
                source_ref=_opaque_source_ref(
                    "knowledge", response.dataset_id, item.document_id, item.segment_id
                ),
                title=item.title,
                summary=item.content,
                locator_value="controlled-knowledge-citation",
                retrieved_at=item.retrieved_at,
                claims=tuple(item.claims),
                provider_dataset_id=response.dataset_id,
                provider_document_id=item.document_id,
                provider_segment_id=item.segment_id,
            )
            for item in response.items
        )
        return GatewayResult(
            status=RetrievalStatus.SUCCEEDED if candidates else RetrievalStatus.EMPTY,
            candidates=candidates,
            total_count=response.total_count,
            snapshot_version=response.snapshot_version,
        )


class ControlledPublicSearchHttpGateway:
    """Search public material using only a pre-sanitized outbound request."""

    def __init__(
        self,
        *,
        endpoint: str,
        api_token: str,
        client: httpx.AsyncClient | None = None,
        limits: ProviderHttpLimits | None = None,
    ) -> None:
        self._endpoint = _validated_https_endpoint(endpoint)
        self._api_token = _validated_token(api_token)
        self._client = client
        _validate_client_policy(client)
        self._limits = limits or ProviderHttpLimits()

    async def search(self, request: ExternalSearchRequest) -> GatewayResult:
        wire_request = ControlledPublicSearchRequest(
            query=request.query,
            query_sha256=request.query_sha256,
            max_results=request.max_results,
            language=request.language,
        )
        payload = await _post_json(
            endpoint=self._endpoint,
            api_token=self._api_token,
            request_payload=wire_request.model_dump(mode="json", by_alias=True),
            client=self._client,
            limits=self._limits,
            code_prefix="CONTROLLED_PUBLIC_SEARCH",
        )
        try:
            response = ControlledPublicSearchResponse.model_validate(payload)
        except ValidationError as exc:
            raise IntelligentAnswerProviderError(
                "CONTROLLED_PUBLIC_SEARCH_RESPONSE_INVALID"
            ) from exc
        if response.query_sha256 != request.query_sha256:
            raise IntelligentAnswerProviderError("CONTROLLED_PUBLIC_SEARCH_BINDING_INVALID")
        candidates = tuple(
            EvidenceCandidate(
                source_type=AdvisorySourceType.PUBLIC_WEB,
                source_ref=_opaque_source_ref("public-web", item.url),
                title=item.title,
                summary=item.summary,
                locator_value=item.url,
                retrieved_at=item.retrieved_at,
                claims=tuple(item.claims),
            )
            for item in response.items
        )
        return GatewayResult(
            status=RetrievalStatus.SUCCEEDED if candidates else RetrievalStatus.EMPTY,
            candidates=candidates,
            total_count=response.total_count,
            snapshot_version=response.snapshot_version,
        )


class DifyAdvisorDraftClient:
    """One-shot Dify client whose only model input is canonical AdvisorModelInput JSON."""

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        response_mode: DifyAdvisorResponseMode,
        client: httpx.AsyncClient | None = None,
        limits: ProviderHttpLimits | None = None,
    ) -> None:
        self._endpoint = _validated_https_endpoint(endpoint)
        self._api_key = _validated_token(api_key)
        self._response_mode = response_mode
        self._client = client
        _validate_client_policy(client)
        self._limits = limits or ProviderHttpLimits(max_response_bytes=512_000)

    async def generate(self, model_input: AdvisorModelInput) -> DifyAdvisorDraftResult:
        input_value = model_input.model_dump(mode="json", by_alias=True)
        _validate_locator_free_model_input(input_value)
        canonical_input = json.dumps(
            input_value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        payload: dict[str, object] = {
            "inputs": {_DIFY_ADVISOR_INPUT_KEY: canonical_input},
            "query": _DIFY_ADVISOR_QUERY,
            "response_mode": self._response_mode.value,
            "user": _DIFY_ADVISOR_USER,
            "auto_generate_name": False,
        }
        try:
            async with asyncio.timeout(self._limits.timeout_seconds):
                if self._response_mode is DifyAdvisorResponseMode.STREAMING:
                    return await self._request_streaming(payload)
                return await self._request_blocking(payload)
        except TimeoutError:
            # A one-shot POST may already have reached Dify.  Preserve the
            # ambiguity fence and never retry or fall back to another mode.
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_TIMEOUT") from None

    async def _request_streaming(self, payload: dict[str, object]) -> DifyAdvisorDraftResult:
        try:
            async with (
                self._borrow_client() as client,
                client.stream(
                    "POST",
                    self._endpoint,
                    json=payload,
                    headers=self._headers("text/event-stream"),
                ) as response,
            ):
                _validate_http_response(
                    response,
                    expected_content_type="text/event-stream",
                    code_prefix="DIFY_ADVISOR",
                )
                return await _consume_dify_advisor_sse(response, self._limits)
        except IntelligentAnswerProviderError:
            raise
        except httpx.HTTPError as exc:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_NETWORK_ERROR") from exc

    async def _request_blocking(self, payload: dict[str, object]) -> DifyAdvisorDraftResult:
        try:
            async with (
                self._borrow_client() as client,
                client.stream(
                    "POST",
                    self._endpoint,
                    json=payload,
                    headers=self._headers("application/json"),
                ) as response,
            ):
                _validate_http_response(
                    response,
                    expected_content_type="application/json",
                    code_prefix="DIFY_ADVISOR",
                )
                body = await _read_bounded_response(response, self._limits, "DIFY_ADVISOR")
        except httpx.HTTPError as exc:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_NETWORK_ERROR") from exc
        try:
            raw = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_INVALID") from exc
        return _parse_dify_blocking_result(raw)

    def _headers(self, accept: str) -> dict[str, str]:
        return {
            "Accept": accept,
            "Accept-Encoding": "identity",
            "Authorization": f"Bearer {self._api_key}",
        }

    @asynccontextmanager
    async def _borrow_client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:
            yield self._client
            return
        timeout = httpx.Timeout(self._limits.timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            yield client


async def _post_json(
    *,
    endpoint: str,
    api_token: str,
    request_payload: dict[str, object],
    client: httpx.AsyncClient | None,
    limits: ProviderHttpLimits,
    code_prefix: str,
) -> object:
    try:
        async with (
            _borrow_http_client(client, limits) as active_client,
            active_client.stream(
                "POST",
                endpoint,
                json=request_payload,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Authorization": f"Bearer {api_token}",
                },
            ) as response,
        ):
            _validate_http_response(
                response,
                expected_content_type="application/json",
                code_prefix=code_prefix,
            )
            body = await _read_bounded_response(response, limits, code_prefix)
    except httpx.HTTPError as exc:
        raise IntelligentAnswerProviderError(f"{code_prefix}_NETWORK_ERROR") from exc
    try:
        return cast(object, json.loads(body))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntelligentAnswerProviderError(f"{code_prefix}_RESPONSE_INVALID") from exc


@asynccontextmanager
async def _borrow_http_client(
    client: httpx.AsyncClient | None,
    limits: ProviderHttpLimits,
) -> AsyncIterator[httpx.AsyncClient]:
    if client is not None:
        yield client
        return
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(limits.timeout_seconds),
        follow_redirects=False,
    ) as active_client:
        yield active_client


def _validate_http_response(
    response: httpx.Response,
    *,
    expected_content_type: str,
    code_prefix: str,
) -> None:
    if response.history or response.is_redirect or response.status_code != 200:
        raise IntelligentAnswerProviderError(f"{code_prefix}_HTTP_ERROR")
    encoding = response.headers.get("content-encoding", "").strip().casefold()
    if encoding not in {"", "identity"}:
        raise IntelligentAnswerProviderError(f"{code_prefix}_CONTENT_ENCODING_UNSUPPORTED")
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
    if content_type != expected_content_type:
        raise IntelligentAnswerProviderError(f"{code_prefix}_CONTENT_TYPE_INVALID")


async def _read_bounded_response(
    response: httpx.Response,
    limits: ProviderHttpLimits,
    code_prefix: str,
) -> bytes:
    body = bytearray()
    if response.is_stream_consumed:
        chunks: AsyncIterator[bytes] = _single_chunk(response.content)
    else:
        chunks = response.aiter_raw()
    async for chunk in chunks:
        if len(body) + len(chunk) > limits.max_response_bytes:
            raise IntelligentAnswerProviderError(f"{code_prefix}_RESPONSE_LIMIT_EXCEEDED")
        body.extend(chunk)
    return bytes(body)


async def _consume_dify_advisor_sse(
    response: httpx.Response,
    limits: ProviderHttpLimits,
) -> DifyAdvisorDraftResult:
    body = bytearray()
    if response.is_stream_consumed:
        chunks: AsyncIterator[bytes] = _single_chunk(response.content)
    else:
        chunks = response.aiter_raw()
    async for chunk in chunks:
        if len(body) + len(chunk) > limits.max_response_bytes:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED")
        body.extend(chunk)
    try:
        text = bytes(body).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID") from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if any(
        len(line.encode("utf-8")) > limits.max_sse_line_bytes for line in normalized.split("\n")
    ):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED")
    events: list[object] = []
    for frame in normalized.split("\n\n"):
        if not frame.strip():
            continue
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
            value = line[5:]
            data_lines.append(value[1:] if value.startswith(" ") else value)
        if not data_lines:
            continue
        raw_event = "\n".join(data_lines)
        if len(raw_event.encode("utf-8")) > limits.max_sse_event_bytes:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED")
        try:
            events.append(json.loads(raw_event))
        except json.JSONDecodeError as exc:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID") from exc
        if len(events) > limits.max_sse_events:
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED")
    return _parse_dify_stream_events(events)


async def _single_chunk(value: bytes) -> AsyncIterator[bytes]:
    yield value


def _parse_dify_stream_events(events: list[object]) -> DifyAdvisorDraftResult:
    draft: AdvisorDraft | None = None
    task_id: str | None = None
    message_id: str | None = None
    conversation_id: str | None = None
    workflow_run_id: str | None = None
    workflow_id: str | None = None
    message_end_seen = False
    workflow_finished_seen = False
    for raw_event in events:
        if not isinstance(raw_event, dict):
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
        event_type = raw_event.get("event")
        if not isinstance(event_type, str):
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
        (
            task_id,
            message_id,
            conversation_id,
            workflow_run_id,
            workflow_id,
        ) = _bind_dify_stream_trace_ids(
            raw_event=raw_event,
            event_type=event_type,
            task_id=task_id,
            message_id=message_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
            workflow_id=workflow_id,
        )
        if event_type == "agent_thought":
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_PRIVATE_REASONING_REJECTED")
        if event_type == "error":
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_ERROR")
        if event_type == "message_replace":
            # Dify uses this event when an already-produced answer is replaced,
            # including content-moderation replacements.  The replacement is
            # not the signed workflow output, so accepting or ignoring it would
            # allow a failed/replaced answer to be persisted as successful.
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_ERROR")
        if event_type == "workflow_finished":
            if workflow_finished_seen:
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_DUPLICATE")
            workflow_finished_seen = True
            data = raw_event.get("data")
            if not isinstance(data, dict):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
            if not isinstance(data.get("status"), str):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
            if data["status"] != "succeeded" or data.get("error") not in (None, ""):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_ERROR")
            outputs = data.get("outputs")
            if not isinstance(outputs, dict) or set(outputs) != {"answer"}:
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID")
            answer = outputs.get("answer")
            if not isinstance(answer, str):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID")
            draft = _parse_advisor_draft(answer)
            continue
        if event_type == "message_end":
            if message_end_seen:
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_DUPLICATE")
            message_end_seen = True
            _required_trace_id(
                _canonical_message_trace_id(raw_event, accept_id_alias=True),
                "message",
            )
            conversation_id = _required_trace_id(raw_event.get("conversation_id"), "conversation")
            metadata = raw_event.get("metadata", {})
            if not isinstance(metadata, dict):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INVALID")
            resources = metadata.get("retriever_resources", [])
            if not isinstance(resources, list) or resources:
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID")
            continue
        if event_type in _DIFY_KNOWN_PASSIVE_EVENTS:
            answer = raw_event.get("answer")
            if answer is not None and (
                not isinstance(answer, str) or _PRIVATE_REASONING_RE.search(answer)
            ):
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_PRIVATE_REASONING_REJECTED")
            continue
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_UNKNOWN_EVENT")
    if (
        draft is None
        or task_id is None
        or message_id is None
        or conversation_id is None
        or not workflow_finished_seen
        or not message_end_seen
    ):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_STREAM_INCOMPLETE")
    return DifyAdvisorDraftResult(
        draft=draft,
        task_id=task_id,
        message_id=message_id,
        conversation_id=conversation_id,
    )


def _bind_dify_stream_trace_ids(
    *,
    raw_event: dict[object, object],
    event_type: str,
    task_id: str | None,
    message_id: str | None,
    conversation_id: str | None,
    workflow_run_id: str | None,
    workflow_id: str | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """Bind every protocol-level trace identifier exposed by a Dify event."""

    task_id = _bind_trace_id(task_id, raw_event.get("task_id"), "task")
    raw_message_id = _canonical_message_trace_id(
        raw_event,
        accept_id_alias=event_type in _DIFY_MESSAGE_EVENTS,
    )
    message_id = _bind_trace_id(message_id, raw_message_id, "message")
    conversation_id = _bind_trace_id(
        conversation_id, raw_event.get("conversation_id"), "conversation"
    )
    workflow_run_id = _bind_trace_id(
        workflow_run_id, raw_event.get("workflow_run_id"), "workflow run"
    )
    workflow_id = _bind_trace_id(workflow_id, raw_event.get("workflow_id"), "workflow")

    data = raw_event.get("data")
    if isinstance(data, dict):
        task_id = _bind_trace_id(task_id, data.get("task_id"), "task")
        message_id = _bind_trace_id(message_id, data.get("message_id"), "message")
        conversation_id = _bind_trace_id(
            conversation_id, data.get("conversation_id"), "conversation"
        )
        workflow_run_id = _bind_trace_id(
            workflow_run_id, data.get("workflow_run_id"), "workflow run"
        )
        workflow_id = _bind_trace_id(workflow_id, data.get("workflow_id"), "workflow")
        if event_type in _DIFY_WORKFLOW_EVENTS:
            workflow_run_id = _bind_trace_id(workflow_run_id, data.get("id"), "workflow run")

    if event_type in _DIFY_WORKFLOW_EVENTS:
        workflow_run_id = _bind_trace_id(workflow_run_id, raw_event.get("id"), "workflow run")
    return task_id, message_id, conversation_id, workflow_run_id, workflow_id


def _canonical_message_trace_id(
    event: dict[object, object],
    *,
    accept_id_alias: bool,
) -> str | None:
    """Return one message ID while rejecting ambiguous Dify event aliases."""

    message_id = event.get("message_id")
    alias_id = event.get("id") if accept_id_alias else None
    canonical: str | None = None
    canonical = _bind_trace_id(canonical, message_id, "message")
    return _bind_trace_id(canonical, alias_id, "message")


def _parse_dify_blocking_result(raw: object) -> DifyAdvisorDraftResult:
    if not isinstance(raw, dict):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_INVALID")
    allowed = {
        "event",
        "task_id",
        "id",
        "message_id",
        "conversation_id",
        "mode",
        "answer",
        "metadata",
        "created_at",
    }
    required = {
        "event",
        "task_id",
        "message_id",
        "conversation_id",
        "answer",
        "metadata",
    }
    if set(raw) - allowed or not required.issubset(raw) or raw.get("event") != "message":
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_INVALID")
    metadata = raw.get("metadata")
    if not isinstance(metadata, dict):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_INVALID")
    resources = metadata.get("retriever_resources", [])
    if not isinstance(resources, list) or resources:
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID")
    answer = raw.get("answer")
    if not isinstance(answer, str):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID")
    return DifyAdvisorDraftResult(
        draft=_parse_advisor_draft(answer),
        task_id=_required_trace_id(raw.get("task_id"), "task"),
        message_id=_required_trace_id(raw.get("message_id"), "message"),
        conversation_id=_required_trace_id(raw.get("conversation_id"), "conversation"),
    )


def _parse_advisor_draft(value: str) -> AdvisorDraft:
    if len(value.encode("utf-8")) > 64_000:
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED")
    if _PRIVATE_REASONING_RE.search(value):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_PRIVATE_REASONING_REJECTED")
    try:
        parsed = json.loads(value)
        draft = AdvisorDraft.model_validate(parsed)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_OUTPUT_INVALID") from exc
    for text in (
        draft.main_answer,
        draft.judgement_summary,
        draft.confidence_note,
        *(item.judgement for item in draft.conflicts),
        *(item.rationale for item in draft.conflicts),
        *draft.next_steps,
    ):
        if _PRIVATE_REASONING_RE.search(text):
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_PRIVATE_REASONING_REJECTED")
    return draft


def _bind_trace_id(current: str | None, value: object, label: str) -> str | None:
    if value is None:
        return current
    validated = _required_trace_id(value, label)
    if current is not None and current != validated:
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_TRACE_MISMATCH")
    return validated


def _required_trace_id(value: object, label: str) -> str:
    del label
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or any(ord(char) < 0x20 for char in value)
    ):
        raise IntelligentAnswerProviderError("DIFY_ADVISOR_TRACE_INVALID")
    return value


def _validate_locator_free_model_input(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key.casefold() in _MODEL_FORBIDDEN_KEYS:
                raise IntelligentAnswerProviderError("DIFY_ADVISOR_MODEL_INPUT_REJECTED")
            _validate_locator_free_model_input(item)
        return
    if isinstance(value, list):
        for item in value:
            _validate_locator_free_model_input(item)
        return
    if isinstance(value, str):
        normalized = _security_normalize(value)
        if _MODEL_FORBIDDEN_STRING_RE.search(normalized) or _PRIVATE_REASONING_RE.search(
            normalized
        ):
            raise IntelligentAnswerProviderError("DIFY_ADVISOR_MODEL_INPUT_REJECTED")


def _security_normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    for _ in range(3):
        decoded = unicodedata.normalize("NFKC", unquote(normalized))
        if decoded == normalized:
            break
        normalized = decoded
    return normalized


def _validated_https_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("provider endpoint must be an absolute credential-free HTTPS URL")
    host = parsed.hostname.casefold()
    if host == "localhost" or host.endswith((".localhost", ".local")):
        raise ValueError("provider endpoint must use a public host")
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ValueError("provider endpoint must use a public host")
    EvidenceLocator(kind=EvidenceLocatorKind.PUBLIC_URL, value=value)
    return value


def _validated_token(value: str) -> str:
    if not 16 <= len(value) <= 4_096 or any(ord(char) < 0x21 for char in value):
        raise ValueError("provider token is invalid")
    return value


def _validate_client_policy(client: httpx.AsyncClient | None) -> None:
    if client is not None and client.follow_redirects:
        raise ValueError("provider HTTP client must not follow redirects")


def _opaque_source_ref(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]
    return f"{prefix}-{digest}"

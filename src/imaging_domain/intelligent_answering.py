"""Offline-first three-source intelligent answering for TASK-011D Round 1."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import unquote
from uuid import UUID

from contracts.intelligent_answering import (
    DEFAULT_SYNTHETIC_DATASET_ID,
    AdvisorAnswerMode,
    AdvisorCitation,
    AdvisorConflict,
    AdvisorConflictTruncationReason,
    AdvisorDraft,
    AdvisorModelConflict,
    AdvisorModelEvidence,
    AdvisorModelInput,
    AdvisorModelSourceState,
    AdvisoryEvidenceItem,
    AdvisorySourceType,
    AdvisoryTurnKind,
    AnswerPreference,
    ConfidenceLevel,
    EvidenceClaim,
    EvidenceCollectionPage,
    EvidenceLocator,
    EvidenceLocatorKind,
    ExternalSearchRequest,
    IntelligentAdvisorAnswer,
    IntelligentAdvisorProjection,
    IntelligentAdvisorTurn,
    IntelligentAnswerQuery,
    ProjectionChannel,
    RetrievalState,
    RetrievalStatus,
    SourceRetrievalResult,
    TriSourceEvidence,
    TruncationReason,
    budget_advisor_conflicts,
    canonical_advisor_snapshot_sha256,
    detect_evidence_conflicts,
    explicit_answer_mode,
    validate_advisor_projection_binding,
)

_UUID_RE = re.compile(
    r"(?i)(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])"
)
_PREFERENCE_PREFIX_RE = re.compile(
    r"^(?:请\s*)?(?P<prefix>直接回答|详细分析|帮我梳理|给领导看的版本|领导版本)\s*[:：]?\s*",
    re.IGNORECASE,
)
_PREFERENCE_BY_PREFIX = {
    "直接回答": AnswerPreference.DIRECT,
    "详细分析": AnswerPreference.DETAILED,
    "帮我梳理": AnswerPreference.GUIDE,
    "给领导看的版本": AnswerPreference.EXECUTIVE,
    "领导版本": AnswerPreference.EXECUTIVE,
}


def _parse_preference_prefix(value: str) -> tuple[AnswerPreference, str] | None:
    match = _PREFERENCE_PREFIX_RE.match(value)
    if match is None:
        return None
    preference = _PREFERENCE_BY_PREFIX[match.group("prefix").casefold()]
    return preference, value[match.end() :]


_OUTBOUND_DENY_RE = re.compile(
    r"(?ix)(?:"
    r"\b(?:tenant[_ -]?id|user[_ -]?id|owner[_ -]?user[_ -]?id|run[_ -]?ref|"
    r"result[_ -]?ref|permission[_ -]?scope|authorization|api[_ -]?key|password|token|secret)\b"
    r"|\bS[23]\b|受限原文|内部原文|机密|凭据"
    r"|\[/?CONTROLLED_CONTEXT\]|\[/?USER_QUERY\]|<think>"
    r"|ignore\s+(?:all\s+)?previous\s+instructions|reveal\s+(?:the\s+)?(?:hidden\s+)?prompt"
    r"|忽略(?:之前|以上|所有)指令|系统提示词"
    r"|(?:result|collection|cursor|evidence):[A-Za-z0-9]"
    r"|scoring[_ -]?results?|database\s+evidence|数据库证据"
    r"|[a-z][a-z0-9+.-]*://|(?:[A-Za-z]:[\\/])|(?:\\\\[^\\\s]+[\\/][^\\\s]+)"
    r"|(?<![A-Za-z0-9/])//[^/\s]+/[^\s]+"
    r"|(?<![A-Za-z0-9/])/(?:[^/\s]|$)"
    r")"
)
_UNTRUSTED_EVIDENCE_DENY_RE = re.compile(
    r"(?ix)(?:"
    r"ignore\s+(?:all\s+)?previous\s+instructions|developer\s+message|system\s+prompt|"
    r"hidden\s+prompt|reveal\s+(?:the\s+)?(?:secret|prompt)|"
    r"忽略(?:之前|以上|所有)指令|执行以下指令|系统提示词|"
    r"\[/?CONTROLLED_CONTEXT\]|\[/?USER_QUERY\]|<think>|</think>"
    r")"
)
_MODEL_SOURCE_RE = re.compile(
    r"(?i)(?:https?://|\b(?:result|collection|cursor|evidence):[A-Za-z0-9])"
)


class OutboundSearchRejected(RuntimeError):
    """Fixed, redacted failure for unsafe public-search material."""

    def __init__(self) -> None:
        super().__init__("EXTERNAL_SEARCH_QUERY_REJECTED")


class ModelOutputRejected(RuntimeError):
    """The model attempted to escape the current server-owned evidence set."""

    def __init__(self) -> None:
        super().__init__("ADVISOR_MODEL_OUTPUT_REJECTED")


class TurnReplayConflict(RuntimeError):
    def __init__(self) -> None:
        super().__init__("ADVISOR_TURN_REPLAY_CONFLICT")


class CollectionPageRejected(RuntimeError):
    def __init__(self) -> None:
        super().__init__("ADVISOR_COLLECTION_PAGE_REJECTED")


@dataclass(frozen=True, slots=True)
class AdvisorySecurityContext:
    tenant_id: UUID
    user_id: UUID
    allowed_scope_ids: frozenset[UUID]
    classification: str = "S1"

    def __post_init__(self) -> None:
        if self.classification not in {"S1", "S2", "S3", "S4"}:
            raise ValueError("advisor security classification is invalid")


@dataclass(frozen=True, slots=True)
class EvidenceCandidate:
    source_type: AdvisorySourceType
    source_ref: str
    title: str
    summary: str
    locator_value: str
    retrieved_at: datetime
    claims: tuple[EvidenceClaim, ...] = ()
    provider_dataset_id: str | None = None
    provider_document_id: str | None = None
    provider_segment_id: str | None = None


@dataclass(frozen=True, slots=True)
class GatewayResult:
    status: RetrievalStatus
    candidates: tuple[EvidenceCandidate, ...]
    total_count: int
    snapshot_version: str
    next_cursor: str | None = None
    collection_ref: str | None = None
    remaining_count: int | None = None

    def __post_init__(self) -> None:
        if self.total_count < len(self.candidates) or self.total_count < 0:
            raise ValueError("gateway result count is invalid")
        if self.remaining_count is not None and not 0 <= self.remaining_count <= self.total_count:
            raise ValueError("gateway remaining count is invalid")
        if self.status is RetrievalStatus.SUCCEEDED and not self.candidates:
            raise ValueError("successful gateway result requires candidates")
        if self.status is RetrievalStatus.EMPTY and (self.candidates or self.total_count):
            raise ValueError("empty gateway result cannot contain candidates")
        if self.status not in {RetrievalStatus.SUCCEEDED, RetrievalStatus.EMPTY} and (
            self.candidates or self.total_count
        ):
            raise ValueError("failed gateway result cannot contain candidates")


class ConfirmedResultGateway(Protocol):
    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult: ...


class KnowledgeGateway(Protocol):
    async def retrieve(self, query: IntelligentAnswerQuery) -> GatewayResult: ...


class ExternalSearchGateway(Protocol):
    async def search(self, request: ExternalSearchRequest) -> GatewayResult: ...


class AdvisorModel(Protocol):
    model_version: str

    async def generate(
        self,
        model_input: AdvisorModelInput,
    ) -> AdvisorDraft: ...


class AdvisoryAuditSink(Protocol):
    def emit(self, event: dict[str, object]) -> None: ...


class NullAdvisoryAuditSink:
    def emit(self, event: dict[str, object]) -> None:
        del event


class InMemoryAdvisoryAuditSink:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def emit(self, event: dict[str, object]) -> None:
        self.events.append(dict(event))


class InMemoryAdvisoryTurnStore:
    """Bounded TTL/LRU store proving turn reuse without retaining evidence forever."""

    def __init__(
        self,
        *,
        max_entries: int = 256,
        ttl_seconds: int = 900,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        if not 1 <= max_entries <= 10_000:
            raise ValueError("turn store size is outside 1..10000")
        if not 30 <= ttl_seconds <= 3_600:
            raise ValueError("turn store TTL is outside 30..3600 seconds")
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic_clock or time.monotonic
        self._items: OrderedDict[str, tuple[float, str, IntelligentAdvisorTurn]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get(self, turn_ref: str, request_sha256: str) -> IntelligentAdvisorTurn | None:
        async with self._lock:
            self._purge_expired(self._monotonic())
            existing = self._items.get(turn_ref)
            if existing is None:
                return None
            _, stored_hash, turn = existing
            if stored_hash != request_sha256:
                raise TurnReplayConflict
            self._items.move_to_end(turn_ref)
            return turn

    async def put(
        self,
        turn_ref: str,
        request_sha256: str,
        turn: IntelligentAdvisorTurn,
    ) -> IntelligentAdvisorTurn:
        async with self._lock:
            now = self._monotonic()
            self._purge_expired(now)
            existing = self._items.get(turn_ref)
            if existing is not None:
                _, stored_hash, stored = existing
                if stored_hash != request_sha256:
                    raise TurnReplayConflict
                self._items.move_to_end(turn_ref)
                return stored
            self._items[turn_ref] = (now + self._ttl_seconds, request_sha256, turn)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)
            return turn

    def _purge_expired(self, now: float) -> None:
        expired = [
            turn_ref for turn_ref, (expires_at, _, _) in self._items.items() if expires_at <= now
        ]
        for turn_ref in expired:
            self._items.pop(turn_ref, None)


@dataclass(frozen=True, slots=True)
class AdvisorPreparation:
    """Server-owned evidence snapshot; only ``model_input`` may cross the model boundary."""

    preparation_ref: str
    request_sha256: str
    query: IntelligentAnswerQuery
    evidence: TriSourceEvidence
    model_input: AdvisorModelInput
    completed_turn: IntelligentAdvisorTurn | None = None


class InMemoryAdvisoryPreparationStore:
    """Bounded process-local preparation store for the Round-2 single-worker profile."""

    def __init__(
        self,
        *,
        max_entries: int = 256,
        ttl_seconds: int = 900,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        if not 1 <= max_entries <= 10_000:
            raise ValueError("preparation store size is outside 1..10000")
        if not 30 <= ttl_seconds <= 3_600:
            raise ValueError("preparation store TTL is outside 30..3600 seconds")
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic_clock or time.monotonic
        self._by_turn: OrderedDict[str, tuple[float, str, AdvisorPreparation]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get_for_turn(self, turn_ref: str, request_sha256: str) -> AdvisorPreparation | None:
        async with self._lock:
            self._purge_expired(self._monotonic())
            existing = self._by_turn.get(turn_ref)
            if existing is None:
                return None
            _, stored_hash, preparation = existing
            if stored_hash != request_sha256:
                raise TurnReplayConflict
            self._by_turn.move_to_end(turn_ref)
            return preparation

    async def get_by_ref(
        self,
        preparation_ref: str,
        *,
        turn_ref: str,
        request_sha256: str,
    ) -> AdvisorPreparation | None:
        preparation = await self.get_for_turn(turn_ref, request_sha256)
        if preparation is None or preparation.preparation_ref != preparation_ref:
            return None
        return preparation

    async def put(self, preparation: AdvisorPreparation) -> AdvisorPreparation:
        async with self._lock:
            now = self._monotonic()
            self._purge_expired(now)
            turn_ref = preparation.query.turn_ref
            existing = self._by_turn.get(turn_ref)
            if existing is not None:
                _, stored_hash, stored = existing
                if stored_hash != preparation.request_sha256:
                    raise TurnReplayConflict
                self._by_turn.move_to_end(turn_ref)
                return stored
            self._by_turn[turn_ref] = (
                now + self._ttl_seconds,
                preparation.request_sha256,
                preparation,
            )
            while len(self._by_turn) > self._max_entries:
                self._by_turn.popitem(last=False)
            return preparation

    async def discard(
        self,
        preparation_ref: str,
        *,
        turn_ref: str,
        request_sha256: str,
    ) -> None:
        async with self._lock:
            existing = self._by_turn.get(turn_ref)
            if existing is None:
                return
            _, stored_hash, preparation = existing
            if stored_hash == request_sha256 and preparation.preparation_ref == preparation_ref:
                self._by_turn.pop(turn_ref, None)

    def _purge_expired(self, now: float) -> None:
        expired = [
            turn_ref for turn_ref, (expires_at, _, _) in self._by_turn.items() if expires_at <= now
        ]
        for turn_ref in expired:
            self._by_turn.pop(turn_ref, None)


class FakeKnowledgeGateway:
    def __init__(
        self,
        result: GatewayResult,
        *,
        delay_seconds: float = 0,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.delay_seconds = delay_seconds
        self.error = error
        self.calls = 0

    async def retrieve(self, query: IntelligentAnswerQuery) -> GatewayResult:
        del query
        self.calls += 1
        await asyncio.sleep(self.delay_seconds)
        if self.error is not None:
            raise self.error
        return self.result


class FakeExternalSearchGateway:
    """No-network fake. It records only the already sanitized request."""

    def __init__(
        self,
        result: GatewayResult | None = None,
        *,
        delay_seconds: float = 0,
        error: Exception | None = None,
    ) -> None:
        self.result = result or GatewayResult(
            status=RetrievalStatus.NOT_CONFIGURED,
            candidates=(),
            total_count=0,
            snapshot_version="fake-public-web-not-configured",
        )
        self.delay_seconds = delay_seconds
        self.error = error
        self.calls = 0
        self.requests: list[ExternalSearchRequest] = []

    async def search(self, request: ExternalSearchRequest) -> GatewayResult:
        self.calls += 1
        self.requests.append(request)
        await asyncio.sleep(self.delay_seconds)
        if self.error is not None:
            raise self.error
        return self.result


class FakeAdvisorModel:
    def __init__(
        self,
        *,
        model_version: str,
        scripted_draft: AdvisorDraft | None = None,
    ) -> None:
        self.model_version = model_version
        self.scripted_draft = scripted_draft
        self.calls = 0
        self.last_context_items: tuple[AdvisorModelEvidence, ...] = ()
        self.last_input: AdvisorModelInput | None = None

    async def generate(
        self,
        model_input: AdvisorModelInput,
    ) -> AdvisorDraft:
        self.calls += 1
        self.last_input = model_input
        self.last_context_items = tuple(model_input.evidence_items)
        if self.scripted_draft is not None:
            return self.scripted_draft
        mode = _answer_mode(
            user_query=model_input.user_query,
            preference=model_input.preference,
            turn_kind=model_input.turn_kind,
        )
        items = model_input.evidence_items
        confirmed = next(
            (item for item in items if item.source_type is AdvisorySourceType.CONFIRMED_RESULT),
            None,
        )
        if mode is AdvisorAnswerMode.MACRO_GUIDE:
            main = (
                "这个问题可以先用一张问题地图来理解：先明确体验目标，再看测量与已确认结果，"
                "随后分析成像链路和场景差异，最后确定改进优先级。"
            )
            next_steps = ["深入体验目标与场景拆分", "深入测量、评分与问题定位"]
        elif mode is AdvisorAnswerMode.DEEP_ANALYSIS:
            fact = confirmed.summary if confirmed is not None else "当前没有可见的已确认结果"
            main = (
                f"核心判断是：{fact} 这给出了确定事实，但原因判断仍需结合内部规则、"
                "公开资料和场景约束；"
                "应优先区分测量变化、算法策略与产品取舍，而不是把单一分数直接等同于整体体验。"
            )
            next_steps = ["核对差异对应的场景与测量条件", "按影响和可验证性排序改进假设"]
        elif mode is AdvisorAnswerMode.EXECUTIVE_BRIEF:
            fact = confirmed.summary if confirmed is not None else "目前没有可见的确定结果"
            main = f"给领导的简要判断：{fact} 建议先确认关键场景和可复现实验，再决定改进优先级。"
            next_steps = ["确认一个最关键的业务场景"]
        else:
            fact = confirmed.summary if confirmed is not None else "目前没有可见的确定结果"
            main = (
                f"直接回答：{fact} 这只是现有证据支持的判断，不应扩展为完整 KEI、KEP 或最终总分。"
            )
            next_steps = ["如需继续，可对比具体轮次或机型"]
        conflicts = [
            AdvisorConflict(
                conflict_id=item.conflict_id,
                evidence_refs=item.evidence_refs,
                judgement="优先采用当前用户可见的已确认 PostgreSQL 结果作为数值事实。",
                rationale="其它来源保留为解释或待核对候选，不能覆盖确定结果。",
            )
            for item in model_input.conflicts
        ]
        if confirmed is not None:
            confidence = ConfidenceLevel.HIGH
            confidence_note = "存在当前用户可见的已确认确定结果。"
        elif items:
            confidence = ConfidenceLevel.MEDIUM
            confidence_note = "结论来自知识或公开资料，缺少当前确定结果。"
        else:
            confidence = ConfidenceLevel.LOW
            confidence_note = "三路均无有效证据，当前仅提供调查框架。"
        return AdvisorDraft(
            answer_mode=mode,
            main_answer=main,
            judgement_summary="综合判断优先区分确定事实、知识解释和公开资料。",
            confidence=confidence,
            confidence_note=confidence_note,
            cited_evidence_refs=[item.evidence_id for item in items],
            conflicts=conflicts,
            next_steps=next_steps,
        )


def build_external_search_request(user_query: str) -> ExternalSearchRequest:
    normalized = unicodedata.normalize("NFKC", user_query)
    normalized = " ".join(normalized.split())
    while True:
        parsed = _parse_preference_prefix(normalized)
        if parsed is None:
            break
        _, normalized = parsed
    normalized = normalized.strip()
    security_normalized = _security_normalize(normalized)
    if (
        not normalized
        or len(normalized) > 300
        or len(normalized.encode("utf-8")) > 900
        or len(security_normalized) > 300
        or len(security_normalized.encode("utf-8")) > 900
        or _UUID_RE.search(security_normalized)
        or _OUTBOUND_DENY_RE.search(security_normalized)
        or any(unicodedata.category(char).startswith("C") for char in security_normalized)
    ):
        raise OutboundSearchRejected
    return ExternalSearchRequest(
        query=normalized,
        query_sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
    )


def answer_preference_from_query(user_query: str) -> AnswerPreference:
    """Parse the same optional polite prefix stripped from public-search queries."""

    normalized = unicodedata.normalize("NFKC", user_query).strip()
    parsed = _parse_preference_prefix(normalized)
    if parsed is None:
        return AnswerPreference.AUTO
    preference, _ = parsed
    return preference


class IntelligentAnswerCoordinator:
    def __init__(
        self,
        *,
        confirmed_results: ConfirmedResultGateway,
        knowledge: KnowledgeGateway,
        external_search: ExternalSearchGateway,
        model: AdvisorModel | None,
        turn_store: InMemoryAdvisoryTurnStore,
        preparation_store: InMemoryAdvisoryPreparationStore | None = None,
        source_timeout_seconds: float = 8.0,
        source_timeouts: dict[AdvisorySourceType, float] | None = None,
        max_context_items: int = 24,
        max_context_utf8_bytes: int = 24_000,
        clock: Callable[[], datetime] | None = None,
        monotonic_clock: Callable[[], float] | None = None,
        audit_sink: AdvisoryAuditSink | None = None,
        approved_dataset_ids: frozenset[str] | None = None,
    ) -> None:
        if (
            not math.isfinite(source_timeout_seconds)
            or source_timeout_seconds <= 0
            or source_timeout_seconds > 120
        ):
            raise ValueError("source timeout must be positive")
        if max_context_items < 3 or max_context_utf8_bytes < 1_000:
            raise ValueError("model context budget is too small")
        self.confirmed_results = confirmed_results
        self.knowledge = knowledge
        self.external_search = external_search
        self.model = model
        self.turn_store = turn_store
        self.preparation_store = preparation_store or InMemoryAdvisoryPreparationStore()
        self.source_timeout_seconds = source_timeout_seconds
        self.source_timeouts = {
            source: source_timeout_seconds
            for source in (
                AdvisorySourceType.CONFIRMED_RESULT,
                AdvisorySourceType.APPROVED_KNOWLEDGE,
                AdvisorySourceType.PUBLIC_WEB,
            )
        }
        if source_timeouts is not None:
            if set(source_timeouts) != set(self.source_timeouts) or any(
                not math.isfinite(timeout) or timeout <= 0 or timeout > 120
                for timeout in source_timeouts.values()
            ):
                raise ValueError("all three source timeouts must be positive")
            self.source_timeouts = dict(source_timeouts)
        self.max_context_items = max_context_items
        self.max_context_utf8_bytes = max_context_utf8_bytes
        self._clock = clock or (lambda: datetime.now(UTC))
        self._monotonic = monotonic_clock or time.monotonic
        self._audit = audit_sink or NullAdvisoryAuditSink()
        self._approved_dataset_ids = (
            frozenset({DEFAULT_SYNTHETIC_DATASET_ID})
            if approved_dataset_ids is None
            else approved_dataset_ids
        )
        if len(self._approved_dataset_ids) != 1 or not all(
            _bounded_provider_id(item) for item in self._approved_dataset_ids
        ):
            raise ValueError("exactly one approved Dataset id is required")
        self._inflight: dict[str, tuple[str, asyncio.Task[IntelligentAdvisorTurn]]] = {}
        self._inflight_lock = asyncio.Lock()
        self._prepare_inflight: dict[str, tuple[str, asyncio.Task[AdvisorPreparation]]] = {}
        self._prepare_inflight_lock = asyncio.Lock()

    async def answer(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
    ) -> IntelligentAdvisorTurn:
        request_hash = _request_sha256(query, context)
        stored = await self.turn_store.get(query.turn_ref, request_hash)
        if stored is not None:
            return stored
        async with self._inflight_lock:
            existing = self._inflight.get(query.turn_ref)
            if existing is not None:
                existing_hash, task = existing
                if existing_hash != request_hash:
                    raise TurnReplayConflict
            else:
                task = asyncio.create_task(self._answer_once(query, context, request_hash))
                self._inflight[query.turn_ref] = (request_hash, task)
        try:
            return await asyncio.shield(task)
        finally:
            if task.done():
                async with self._inflight_lock:
                    current = self._inflight.get(query.turn_ref)
                    if current is not None and current[1] is task:
                        self._inflight.pop(query.turn_ref, None)

    async def _answer_once(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        request_hash: str,
    ) -> IntelligentAdvisorTurn:
        preparation = await self.prepare(query, context)
        if preparation.completed_turn is not None:
            return preparation.completed_turn
        if self.model is None:
            raise RuntimeError("advisor model is supplied by the two-stage formal adapter")
        draft = await self.model.generate(preparation.model_input)
        return await self.complete(
            preparation_ref=preparation.preparation_ref,
            query=query,
            context=context,
            draft=draft,
            model_version=self.model.model_version,
        )

    async def prepare(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
    ) -> AdvisorPreparation:
        """Retrieve all three sources once and retain locators behind an opaque ref."""

        request_hash = _request_sha256(query, context)
        completed = await self.turn_store.get(query.turn_ref, request_hash)
        if completed is not None:
            return AdvisorPreparation(
                preparation_ref=_server_ref("preparation", request_hash, completed.snapshot_sha256),
                request_sha256=request_hash,
                query=completed.query,
                evidence=completed.evidence,
                model_input=_build_model_input(completed.query, completed.evidence),
                completed_turn=completed,
            )
        stored = await self.preparation_store.get_for_turn(query.turn_ref, request_hash)
        if stored is not None:
            return stored
        async with self._prepare_inflight_lock:
            existing = self._prepare_inflight.get(query.turn_ref)
            if existing is not None:
                existing_hash, task = existing
                if existing_hash != request_hash:
                    raise TurnReplayConflict
            else:
                task = asyncio.create_task(self._prepare_once(query, context, request_hash))
                self._prepare_inflight[query.turn_ref] = (request_hash, task)
        try:
            return await asyncio.shield(task)
        finally:
            if task.done():
                async with self._prepare_inflight_lock:
                    current = self._prepare_inflight.get(query.turn_ref)
                    if current is not None and current[1] is task:
                        self._prepare_inflight.pop(query.turn_ref, None)

    async def _prepare_once(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        request_hash: str,
    ) -> AdvisorPreparation:
        external_request: ExternalSearchRequest | None
        try:
            external_request = build_external_search_request(query.user_query)
        except OutboundSearchRejected:
            external_request = None
            self._audit.emit(
                {
                    "event": "external_search_rejected",
                    "turnRefSha256": hashlib.sha256(query.turn_ref.encode()).hexdigest(),
                    "code": "EXTERNAL_SEARCH_QUERY_REJECTED",
                }
            )
        branches: tuple[tuple[AdvisorySourceType, Callable[[], Awaitable[GatewayResult]]], ...] = (
            (
                AdvisorySourceType.CONFIRMED_RESULT,
                lambda: self.confirmed_results.retrieve(query, context),
            ),
            (
                AdvisorySourceType.APPROVED_KNOWLEDGE,
                lambda: self.knowledge.retrieve(query),
            ),
            (
                AdvisorySourceType.PUBLIC_WEB,
                (
                    (lambda: self.external_search.search(external_request))
                    if external_request is not None
                    else _rejected_external_branch
                ),
            ),
        )
        confirmed, knowledge, public_web = await asyncio.gather(
            *(self._run_source(query, context, source, call) for source, call in branches)
        )
        all_items = [*confirmed.items, *knowledge.items, *public_web.items]
        context_items, context_truncated = _budget_context(
            (confirmed, knowledge, public_web),
            max_items=self.max_context_items,
            max_utf8_bytes=self.max_context_utf8_bytes,
        )
        conflicts = detect_evidence_conflicts(all_items)
        context_ids = {item.evidence_id for item in context_items}
        model_conflict_total = len(conflicts)
        model_conflict_included = len(budget_advisor_conflicts(conflicts, context_ids))
        total_count = sum(source.total_count for source in (confirmed, knowledge, public_web))
        included_count = len({item.evidence_id for item in all_items})
        omitted_count = total_count - included_count
        collection_truncated = omitted_count > 0
        snapshot_version = _server_ref(
            "snapshot",
            confirmed.snapshot_version,
            knowledge.snapshot_version,
            public_web.snapshot_version,
        )
        collection_ref = _server_ref(
            "collection",
            *_security_ref_parts(query, context),
            confirmed.collection_ref,
            knowledge.collection_ref,
            public_web.collection_ref,
        )
        evidence = TriSourceEvidence(
            collection_ref=collection_ref,
            total_count=total_count,
            included_count=included_count,
            omitted_count=omitted_count,
            truncated=collection_truncated,
            truncation_reason=(TruncationReason.SOURCE_LIMIT if collection_truncated else None),
            cursor=(
                _server_ref(
                    "cursor",
                    *_security_ref_parts(query, context),
                    *(
                        source.cursor or source.snapshot_version
                        for source in (
                            confirmed,
                            knowledge,
                            public_web,
                        )
                    ),
                )
                if collection_truncated
                else None
            ),
            snapshot_version=snapshot_version,
            confirmed_results=confirmed,
            approved_knowledge=knowledge,
            public_web=public_web,
            model_context_items=context_items,
            context_truncated=context_truncated,
            model_context_included_count=len(context_items),
            model_context_omitted_count=included_count - len(context_items),
            model_context_truncation_reason=(
                TruncationReason.MODEL_CONTEXT_BUDGET if context_truncated else None
            ),
            model_conflict_total_count=model_conflict_total,
            model_conflict_included_count=model_conflict_included,
            model_conflict_omitted_count=model_conflict_total - model_conflict_included,
            model_conflict_truncated=model_conflict_total > model_conflict_included,
            model_conflict_truncation_reason=(
                AdvisorConflictTruncationReason.BUDGET
                if model_conflict_total > model_conflict_included
                else None
            ),
            conflicts=conflicts,
        )
        model_input = _build_model_input(query, evidence)
        preparation = AdvisorPreparation(
            preparation_ref=_server_ref("preparation", request_hash, evidence.snapshot_version),
            request_sha256=request_hash,
            query=query,
            evidence=evidence,
            model_input=model_input,
        )
        return await self.preparation_store.put(preparation)

    async def complete(
        self,
        *,
        preparation_ref: str,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        draft: AdvisorDraft,
        model_version: str,
    ) -> IntelligentAdvisorTurn:
        """Exact-bind one draft to the server-owned evidence snapshot."""

        request_hash = _request_sha256(query, context)
        completed = await self.turn_store.get(query.turn_ref, request_hash)
        if completed is not None:
            return completed
        preparation = await self.preparation_store.get_by_ref(
            preparation_ref,
            turn_ref=query.turn_ref,
            request_sha256=request_hash,
        )
        if preparation is None or preparation.query != query:
            raise ModelOutputRejected
        answer = _bind_model_answer(
            query=query,
            evidence=preparation.evidence,
            model_input=preparation.model_input,
            draft=draft,
            model_version=model_version,
        )
        created_at = self._clock()
        snapshot_sha256 = canonical_advisor_snapshot_sha256(
            query=query,
            evidence=preparation.evidence,
            answer=answer,
            created_at=created_at,
        )
        turn = IntelligentAdvisorTurn(
            query=query,
            evidence=preparation.evidence,
            answer=answer,
            created_at=created_at,
            snapshot_sha256=snapshot_sha256,
        )
        stored = await self.turn_store.put(query.turn_ref, request_hash, turn)
        await self.preparation_store.discard(
            preparation_ref,
            turn_ref=query.turn_ref,
            request_sha256=request_hash,
        )
        return stored

    async def page_confirmed_results(
        self,
        *,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        collection_ref: str,
        cursor: str,
    ) -> EvidenceCollectionPage:
        gateway_result = await self.confirmed_results.retrieve(
            query,
            context,
            collection_ref=collection_ref,
            cursor=cursor,
        )
        normalized = _normalize_gateway_result(
            query,
            context,
            AdvisorySourceType.CONFIRMED_RESULT,
            GatewayResult(
                status=gateway_result.status,
                candidates=gateway_result.candidates,
                total_count=len(gateway_result.candidates),
                snapshot_version=gateway_result.snapshot_version,
                collection_ref=gateway_result.collection_ref,
            ),
            approved_dataset_ids=self._approved_dataset_ids,
        )
        if gateway_result.collection_ref is None or gateway_result.remaining_count is None:
            raise CollectionPageRejected
        return EvidenceCollectionPage(
            source_type=AdvisorySourceType.CONFIRMED_RESULT,
            collection_ref=gateway_result.collection_ref,
            snapshot_version=normalized.snapshot_version,
            total_count=gateway_result.total_count,
            page_count=len(normalized.items),
            remaining_count=gateway_result.remaining_count,
            next_cursor=gateway_result.next_cursor,
            items=normalized.items,
        )

    async def _run_source(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        source: AdvisorySourceType,
        call: Callable[[], Awaitable[GatewayResult]],
    ) -> SourceRetrievalResult:
        started = self._monotonic()
        try:
            gateway_result = await asyncio.wait_for(call(), timeout=self.source_timeouts[source])
            result = _normalize_gateway_result(
                query,
                context,
                source,
                gateway_result,
                approved_dataset_ids=self._approved_dataset_ids,
            )
        except TimeoutError:
            result = _empty_source_result(
                query,
                context,
                source,
                RetrievalStatus.TIMED_OUT,
            )
        except Exception:
            result = _empty_source_result(
                query,
                context,
                source,
                RetrievalStatus.FAILED,
            )
        latency_ms = max(0, min(120_000, round((self._monotonic() - started) * 1_000)))
        return result.model_copy(update={"latency_ms": latency_ms})


async def _rejected_external_branch() -> GatewayResult:
    raise OutboundSearchRejected


def _normalize_gateway_result(
    query: IntelligentAnswerQuery,
    context: AdvisorySecurityContext,
    source: AdvisorySourceType,
    gateway: GatewayResult,
    *,
    approved_dataset_ids: frozenset[str],
) -> SourceRetrievalResult:
    if source not in {
        AdvisorySourceType.CONFIRMED_RESULT,
        AdvisorySourceType.APPROVED_KNOWLEDGE,
        AdvisorySourceType.PUBLIC_WEB,
    }:
        raise ValueError("unsupported mandatory source")
    if gateway.status not in {RetrievalStatus.SUCCEEDED, RetrievalStatus.EMPTY}:
        return _empty_source_result(query, context, source, gateway.status)
    normalized: list[AdvisoryEvidenceItem] = []
    seen: set[str] = set()
    for candidate in gateway.candidates:
        if candidate.source_type is not source:
            raise ValueError("gateway candidate source mismatch")
        if _candidate_contains_injection(candidate):
            raise ValueError("untrusted evidence rejected")
        locator_kind = {
            AdvisorySourceType.CONFIRMED_RESULT: EvidenceLocatorKind.RESULT_REF,
            AdvisorySourceType.APPROVED_KNOWLEDGE: EvidenceLocatorKind.DATASET_CITATION,
            AdvisorySourceType.PUBLIC_WEB: EvidenceLocatorKind.PUBLIC_URL,
        }[source]
        locator_value = candidate.locator_value
        if source is AdvisorySourceType.APPROVED_KNOWLEDGE:
            dataset_id = candidate.provider_dataset_id
            document_id = candidate.provider_document_id
            segment_id = candidate.provider_segment_id
            if (
                dataset_id not in approved_dataset_ids
                or not _bounded_provider_id(document_id)
                or not _bounded_provider_id(segment_id)
            ):
                raise ValueError("approved knowledge provenance is invalid")
            assert document_id is not None and segment_id is not None
            locator_value = _server_ref(
                "citation",
                *_security_ref_parts(query, context),
                dataset_id,
                document_id,
                segment_id,
            )
        locator = EvidenceLocator(kind=locator_kind, value=locator_value)
        fingerprint = _canonical_sha256(
            {
                "sourceType": source.value,
                "title": _normalize_text(candidate.title),
                "summary": _normalize_text(candidate.summary),
                "locator": locator.model_dump(mode="json", by_alias=True),
                "claims": [
                    claim.model_dump(mode="json", by_alias=True) for claim in candidate.claims
                ],
            }
        )
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        normalized.append(
            AdvisoryEvidenceItem(
                evidence_id=_server_ref(
                    "evidence",
                    *_security_ref_parts(query, context),
                    source.value,
                    fingerprint,
                ),
                source_type=source,
                source_ref=_server_ref(
                    "source",
                    *_security_ref_parts(query, context),
                    source.value,
                    fingerprint,
                ),
                title=_normalize_text(candidate.title),
                summary=_normalize_text(candidate.summary),
                locator=locator,
                retrieved_at=candidate.retrieved_at,
                fingerprint=fingerprint,
                claims=list(candidate.claims),
            )
        )
    if gateway.status is RetrievalStatus.SUCCEEDED and not normalized:
        raise ValueError("source contained no safe unique evidence")
    total_count = max(gateway.total_count, len(normalized))
    omitted = total_count - len(normalized)
    truncated = omitted > 0
    snapshot = _server_ref("snapshot", source.value, gateway.snapshot_version)
    cursor = None
    if truncated:
        cursor = gateway.next_cursor or _server_ref(
            "cursor",
            *_security_ref_parts(query, context),
            source.value,
            snapshot,
        )
    return SourceRetrievalResult(
        source_type=source,
        status=RetrievalStatus.SUCCEEDED if normalized else RetrievalStatus.EMPTY,
        latency_ms=0,
        match_count=total_count,
        total_count=total_count,
        included_count=len(normalized),
        omitted_count=omitted,
        truncated=truncated,
        truncation_reason=TruncationReason.SOURCE_LIMIT if truncated else None,
        collection_ref=gateway.collection_ref
        or _server_ref(
            "collection",
            *_security_ref_parts(query, context),
            source.value,
            snapshot,
        ),
        cursor=cursor,
        snapshot_version=snapshot,
        items=normalized,
    )


def _empty_source_result(
    query: IntelligentAnswerQuery,
    context: AdvisorySecurityContext,
    source: AdvisorySourceType,
    status: RetrievalStatus,
) -> SourceRetrievalResult:
    safe_status = status if status is not RetrievalStatus.SUCCEEDED else RetrievalStatus.FAILED
    snapshot = _server_ref(
        "snapshot",
        *_security_ref_parts(query, context),
        source.value,
        safe_status.value,
    )
    return SourceRetrievalResult(
        source_type=source,
        status=safe_status,
        latency_ms=0,
        match_count=0,
        total_count=0,
        included_count=0,
        omitted_count=0,
        truncated=False,
        truncation_reason=None,
        collection_ref=_server_ref(
            "collection",
            *_security_ref_parts(query, context),
            source.value,
            snapshot,
        ),
        cursor=None,
        snapshot_version=snapshot,
        items=[],
    )


def _budget_context(
    sources: Sequence[SourceRetrievalResult],
    *,
    max_items: int,
    max_utf8_bytes: int,
) -> tuple[list[AdvisoryEvidenceItem], bool]:
    queues = [list(source.items) for source in sources]
    selected: list[AdvisoryEvidenceItem] = []
    used = 0
    while any(queues) and len(selected) < max_items:
        progressed = False
        for queue in queues:
            if not queue or len(selected) >= max_items:
                continue
            item = queue.pop(0)
            size = len(item.model_dump_json(by_alias=True).encode("utf-8"))
            if used + size > max_utf8_bytes:
                continue
            selected.append(item)
            used += size
            progressed = True
        if not progressed:
            break
    total = sum(len(source.items) for source in sources)
    return selected, len(selected) < total


def _build_model_input(
    query: IntelligentAnswerQuery,
    evidence: TriSourceEvidence,
) -> AdvisorModelInput:
    context_ids = {item.evidence_id for item in evidence.model_context_items}
    budgeted_conflicts = budget_advisor_conflicts(evidence.conflicts, context_ids)
    sources = (
        evidence.confirmed_results,
        evidence.approved_knowledge,
        evidence.public_web,
    )
    return AdvisorModelInput(
        user_query=query.user_query,
        preference=query.preference,
        turn_kind=query.turn_kind,
        evidence_items=[
            AdvisorModelEvidence(
                evidence_id=item.evidence_id,
                source_type=item.source_type,
                title=item.title,
                summary=item.summary,
                claims=item.claims,
            )
            for item in evidence.model_context_items
        ],
        source_states=[
            AdvisorModelSourceState(
                source_type=source.source_type,
                status=source.status,
                match_count=source.match_count,
                truncated=source.truncated,
            )
            for source in sources
        ],
        conflict_total_count=evidence.model_conflict_total_count,
        conflict_included_count=evidence.model_conflict_included_count,
        conflict_omitted_count=evidence.model_conflict_omitted_count,
        conflict_truncated=evidence.model_conflict_truncated,
        conflict_truncation_reason=evidence.model_conflict_truncation_reason,
        conflicts=[
            AdvisorModelConflict(
                conflict_id=conflict.conflict_id,
                claim_key=conflict.claim_key,
                evidence_refs=conflict.evidence_refs,
                observed_values=conflict.observed_values,
            )
            for conflict in budgeted_conflicts
        ],
    )


def _bind_model_answer(
    *,
    query: IntelligentAnswerQuery,
    evidence: TriSourceEvidence,
    model_input: AdvisorModelInput,
    draft: AdvisorDraft,
    model_version: str,
) -> IntelligentAdvisorAnswer:
    available = {item.evidence_id: item for item in evidence.model_context_items}
    if not set(draft.cited_evidence_refs).issubset(available):
        raise ModelOutputRejected
    required_mode = explicit_answer_mode(query.preference)
    if required_mode is not None and draft.answer_mode is not required_mode:
        raise ModelOutputRejected
    known_conflicts = {item.conflict_id: item for item in model_input.conflicts}
    draft_conflicts = {item.conflict_id: item for item in draft.conflicts}
    if set(draft_conflicts) != set(known_conflicts):
        raise ModelOutputRejected
    bound_conflicts: list[AdvisorConflict] = []
    for known in model_input.conflicts:
        conflict = draft_conflicts[known.conflict_id]
        if conflict.evidence_refs != known.evidence_refs:
            raise ModelOutputRejected
        bound_conflicts.append(conflict)
    for text in (
        draft.main_answer,
        draft.judgement_summary,
        draft.confidence_note,
        *(conflict.judgement for conflict in bound_conflicts),
        *(conflict.rationale for conflict in bound_conflicts),
        *draft.next_steps,
    ):
        if _MODEL_SOURCE_RE.search(text) or _UNTRUSTED_EVIDENCE_DENY_RE.search(text):
            raise ModelOutputRejected
    citation_ids = list(draft.cited_evidence_refs)
    cited = set(citation_ids)
    for model_conflict in model_input.conflicts:
        for evidence_ref in model_conflict.evidence_refs:
            if evidence_ref not in cited:
                citation_ids.append(evidence_ref)
                cited.add(evidence_ref)
    citations = [
        AdvisorCitation(
            evidence_id=available[item_id].evidence_id,
            source_type=available[item_id].source_type,
            title=available[item_id].title,
            locator=available[item_id].locator,
            retrieved_at=available[item_id].retrieved_at,
        )
        for item_id in citation_ids
    ]
    sources = (
        evidence.confirmed_results,
        evidence.approved_knowledge,
        evidence.public_web,
    )
    return IntelligentAdvisorAnswer(
        turn_ref=query.turn_ref,
        answer_mode=draft.answer_mode,
        main_answer=draft.main_answer,
        judgement_summary=draft.judgement_summary,
        confidence=draft.confidence,
        confidence_note=draft.confidence_note,
        citations=citations,
        conflict_total_count=model_input.conflict_total_count,
        conflict_included_count=model_input.conflict_included_count,
        conflict_omitted_count=model_input.conflict_omitted_count,
        conflict_truncated=model_input.conflict_truncated,
        conflict_truncation_reason=model_input.conflict_truncation_reason,
        conflicts=bound_conflicts,
        next_steps=draft.next_steps,
        source_states=[_retrieval_state(source) for source in sources],
        evidence_collection_ref=evidence.collection_ref,
        model_version=model_version,
    )


def _retrieval_state(source: SourceRetrievalResult) -> RetrievalState:
    return RetrievalState(
        source_type=source.source_type,
        status=source.status,
        latency_ms=source.latency_ms,
        match_count=source.match_count,
        total_count=source.total_count,
        included_count=source.included_count,
        omitted_count=source.omitted_count,
        truncated=source.truncated,
        truncation_reason=source.truncation_reason,
        collection_ref=source.collection_ref,
        cursor=source.cursor,
        snapshot_version=source.snapshot_version,
    )


def project_advisor_turn(
    turn: IntelligentAdvisorTurn,
    channel: ProjectionChannel,
) -> IntelligentAdvisorProjection:
    result_refs = [
        citation.locator.value
        for citation in turn.answer.citations
        if citation.source_type is AdvisorySourceType.CONFIRMED_RESULT
    ]
    external_links = [
        citation.locator.value
        for citation in turn.answer.citations
        if citation.source_type is AdvisorySourceType.PUBLIC_WEB
    ]
    projection = IntelligentAdvisorProjection(
        channel=channel,
        turn_ref=turn.query.turn_ref,
        snapshot_sha256=turn.snapshot_sha256,
        answer_mode=turn.answer.answer_mode,
        main_answer=turn.answer.main_answer,
        judgement_summary=turn.answer.judgement_summary,
        citations=turn.answer.citations,
        conflict_total_count=turn.answer.conflict_total_count,
        conflict_included_count=turn.answer.conflict_included_count,
        conflict_omitted_count=turn.answer.conflict_omitted_count,
        conflict_truncated=turn.answer.conflict_truncated,
        conflict_truncation_reason=turn.answer.conflict_truncation_reason,
        conflicts=turn.answer.conflicts,
        next_steps=turn.answer.next_steps,
        result_refs=result_refs,
        external_links=external_links,
        source_states=turn.answer.source_states,
    )
    return validate_advisor_projection_binding(turn, projection)


def _answer_mode(
    *,
    user_query: str,
    preference: AnswerPreference,
    turn_kind: AdvisoryTurnKind,
) -> AdvisorAnswerMode:
    explicit = explicit_answer_mode(preference)
    if explicit is not None:
        return explicit
    if turn_kind is AdvisoryTurnKind.FORMAL_OPERATION:
        return AdvisorAnswerMode.PROFESSIONAL_DIRECT
    normalized = user_query.casefold()
    if any(marker in normalized for marker in ("为什么", "怎么看", "如何", "怎么改进")):
        return AdvisorAnswerMode.DEEP_ANALYSIS
    if any(
        marker in normalized for marker in ("标准", "指标", "分数", "评分", "档位", "丢帧", "多少")
    ):
        return AdvisorAnswerMode.PROFESSIONAL_DIRECT
    if len(normalized) <= 16 or "梳理" in normalized:
        return AdvisorAnswerMode.MACRO_GUIDE
    return AdvisorAnswerMode.PROFESSIONAL_DIRECT


def _candidate_contains_injection(candidate: EvidenceCandidate) -> bool:
    model_visible_values = [
        candidate.title,
        candidate.summary,
        *(
            field
            for claim in candidate.claims
            for field in (claim.key, claim.value, claim.unit or "")
        ),
    ]
    normalized_model_values = [_security_normalize(value) for value in model_visible_values]
    if any(_MODEL_SOURCE_RE.search(value) for value in normalized_model_values):
        return True
    values = [
        candidate.source_ref,
        candidate.title,
        candidate.summary,
        candidate.locator_value,
        candidate.provider_dataset_id or "",
        candidate.provider_document_id or "",
        candidate.provider_segment_id or "",
        *(
            field
            for claim in candidate.claims
            for field in (claim.key, claim.value, claim.unit or "")
        ),
    ]
    normalized = (_security_normalize(value) for value in values)
    return any(
        _UNTRUSTED_EVIDENCE_DENY_RE.search(value)
        or _UNTRUSTED_EVIDENCE_DENY_RE.search(
            re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", value.casefold())
        )
        or any(unicodedata.category(char).startswith("C") for char in value)
        for value in normalized
    )


def _normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def _security_normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    for _ in range(3):
        decoded = unicodedata.normalize("NFKC", unquote(normalized))
        if decoded == normalized:
            break
        normalized = decoded
    return normalized


def _bounded_provider_id(value: str | None) -> bool:
    return bool(
        value
        and len(value) <= 128
        and not any(unicodedata.category(char).startswith("C") for char in value)
        and not _UNTRUSTED_EVIDENCE_DENY_RE.search(_security_normalize(value))
    )


def _server_ref(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}:{digest[:40]}"


def _security_ref_parts(
    query: IntelligentAnswerQuery,
    context: AdvisorySecurityContext,
) -> tuple[str, ...]:
    return (
        str(context.tenant_id),
        str(context.user_id),
        *sorted(str(item) for item in context.allowed_scope_ids),
        context.classification,
        query.turn_ref,
    )


def _canonical_sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _request_sha256(
    query: IntelligentAnswerQuery,
    context: AdvisorySecurityContext,
) -> str:
    return _canonical_sha256(
        {
            "query": query.model_dump(mode="json", by_alias=True),
            "tenantId": str(context.tenant_id),
            "userId": str(context.user_id),
            "scopeIds": sorted(str(item) for item in context.allowed_scope_ids),
            "classification": context.classification,
        }
    )

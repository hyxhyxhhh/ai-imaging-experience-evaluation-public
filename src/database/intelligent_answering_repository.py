"""Read-only PostgreSQL selector for TASK-011D confirmed result evidence."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Select

from contracts.intelligent_answering import (
    AdvisorySourceType,
    EvidenceClaim,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from contracts.scoring_slice import BaseTierResultV1, ScoreAvailability
from database.models import ConversationRow, ScoringResultRow
from database.scoring_repository import SqlAlchemyScoringRepository
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    CollectionPageRejected,
    EvidenceCandidate,
    GatewayResult,
)
from imaging_domain.persistence import RepositoryError

_MAX_CONFIRMED_CLAIMS = 30
_MAX_CONFIRMED_SUMMARY_CHARS = 2_000


def build_confirmed_result_candidate_select(
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    allowed_scope_ids: frozenset[UUID],
    classification: str,
    max_collection_size: int,
) -> Select[tuple[ScoringResultRow]]:
    """Build the exact bounded initial selector used by runtime and EXPLAIN gates."""

    if (
        not allowed_scope_ids
        or classification not in {"S1", "S2", "S3", "S4"}
        or not 1 <= max_collection_size <= 10_000
    ):
        raise ValueError("confirmed result selector authority is invalid")
    return (
        select(ScoringResultRow)
        .where(
            ScoringResultRow.tenant_id == tenant_id,
            ScoringResultRow.owner_user_id == owner_user_id,
            ScoringResultRow.permission_scope_id.in_(allowed_scope_ids),
            ScoringResultRow.classification == classification,
        )
        .order_by(
            ScoringResultRow.created_at.desc(),
            ScoringResultRow.id.desc(),
        )
        .limit(max_collection_size + 1)
    )


@dataclass(frozen=True, slots=True)
class _CursorState:
    snapshot_version: str
    next_offset: int
    total_count: int


@dataclass(frozen=True, slots=True)
class ConfirmedResultCollectionItem:
    row_id: UUID
    row_version: str


@dataclass(frozen=True, slots=True)
class ConfirmedResultCollectionSnapshot:
    collection_ref: str
    binding: str
    snapshot_version: str
    items: tuple[ConfirmedResultCollectionItem, ...]


class ConfirmedResultCollectionStore(Protocol):
    """Bounded server-side store for a stable, authorized result collection."""

    def put(self, snapshot: ConfirmedResultCollectionSnapshot) -> None: ...

    def get(self, collection_ref: str) -> ConfirmedResultCollectionSnapshot | None: ...


class InMemoryConfirmedResultCollectionStore:
    """Round-1 bounded store; production may inject a shared implementation."""

    def __init__(
        self,
        *,
        max_collections: int = 256,
        max_items_per_collection: int = 10_000,
        ttl_seconds: int = 900,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        if not 1 <= max_collections <= 10_000:
            raise ValueError("confirmed collection count is outside 1..10000")
        if not 1 <= max_items_per_collection <= 10_000:
            raise ValueError("confirmed collection item count is outside 1..10000")
        if not 30 <= ttl_seconds <= 3_600:
            raise ValueError("confirmed collection TTL is outside 30..3600 seconds")
        self._max_collections = max_collections
        self._max_items_per_collection = max_items_per_collection
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic_clock or time.monotonic
        self._entries: OrderedDict[str, tuple[float, ConfirmedResultCollectionSnapshot]] = (
            OrderedDict()
        )

    def put(self, snapshot: ConfirmedResultCollectionSnapshot) -> None:
        if len(snapshot.items) > self._max_items_per_collection:
            raise RepositoryError(
                "CONFIRMED_RESULT_COLLECTION_TOO_LARGE",
                "Confirmed result collection exceeds the store item bound.",
            )
        now = self._monotonic()
        self._purge_expired(now)
        self._entries.pop(snapshot.collection_ref, None)
        self._entries[snapshot.collection_ref] = (
            now + self._ttl_seconds,
            snapshot,
        )
        while len(self._entries) > self._max_collections:
            self._entries.popitem(last=False)

    def get(self, collection_ref: str) -> ConfirmedResultCollectionSnapshot | None:
        now = self._monotonic()
        self._purge_expired(now)
        entry = self._entries.get(collection_ref)
        if entry is None:
            return None
        self._entries.move_to_end(collection_ref)
        return entry[1]

    def _purge_expired(self, now: float) -> None:
        expired = [
            collection_ref
            for collection_ref, (expires_at, _) in self._entries.items()
            if expires_at <= now
        ]
        for collection_ref in expired:
            self._entries.pop(collection_ref, None)


class SqlAlchemyConfirmedResultGateway:
    """Select immutable, current-authority results without invoking any write path."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        cursor_signing_key: bytes,
        page_size: int = 50,
        max_collection_size: int = 10_000,
        collection_store: ConfirmedResultCollectionStore | None = None,
    ) -> None:
        if not 1 <= page_size <= 200:
            raise ValueError("confirmed result page size is outside 1..200")
        if not page_size <= max_collection_size <= 10_000:
            raise ValueError("confirmed result collection size is outside page_size..10000")
        if len(cursor_signing_key) < 16:
            raise ValueError("cursor signing key must contain at least 16 bytes")
        self._session = session
        self._page_size = page_size
        self._max_collection_size = max_collection_size
        self._cursor_signing_key = cursor_signing_key
        self._collection_store = (
            InMemoryConfirmedResultCollectionStore(max_items_per_collection=max_collection_size)
            if collection_store is None
            else collection_store
        )

    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        if (collection_ref is None) != (cursor is None):
            raise CollectionPageRejected
        paging = collection_ref is not None and cursor is not None
        if not context.allowed_scope_ids:
            if paging:
                raise CollectionPageRejected
            return _empty_gateway("confirmed-empty-no-scope")
        try:
            conversation_id = UUID(query.conversation_id)
        except ValueError:
            if paging:
                raise CollectionPageRejected from None
            return _empty_gateway("confirmed-empty-conversation")
        binding = _collection_binding(query, context)
        cursor_state = (
            self._decode_cursor(
                cursor=cursor,
                collection_ref=collection_ref,
                expected_binding=binding,
            )
            if cursor is not None and collection_ref is not None
            else None
        )
        try:
            conversation = await self._session.scalar(
                select(ConversationRow.id)
                .where(
                    ConversationRow.id == conversation_id,
                    ConversationRow.tenant_id == context.tenant_id,
                    ConversationRow.owner_user_id == context.user_id,
                    ConversationRow.permission_scope_id.in_(context.allowed_scope_ids),
                    ConversationRow.status == "active",
                )
                .limit(1)
            )
            if conversation is None:
                if cursor_state is not None:
                    raise CollectionPageRejected
                return _empty_gateway("confirmed-empty-conversation")
            base_filters = (
                ScoringResultRow.tenant_id == context.tenant_id,
                ScoringResultRow.owner_user_id == context.user_id,
                ScoringResultRow.permission_scope_id.in_(context.allowed_scope_ids),
                ScoringResultRow.classification == context.classification,
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "CONFIRMED_RESULT_QUERY_FAILED",
                "Confirmed results are unavailable.",
            ) from None
        if cursor_state is not None:
            assert collection_ref is not None
            snapshot = self._collection_store.get(collection_ref)
            if snapshot is None or (
                snapshot.binding != binding
                or snapshot.snapshot_version != cursor_state.snapshot_version
                or len(snapshot.items) != cursor_state.total_count
            ):
                raise CollectionPageRejected
            total = len(snapshot.items)
            offset = cursor_state.next_offset
            expected_items = snapshot.items[offset : offset + self._page_size]
            rows, validated = await self._load_page(
                context=context,
                base_filters=base_filters,
                items=expected_items,
            )
            ordered = {row.id: row for row in rows}
            relevant: list[tuple[ScoringResultRow, BaseTierResultV1]] = []
            for item in expected_items:
                row = ordered.get(item.row_id)
                result = validated.get(item.row_id)
                if (
                    row is None
                    or result is None
                    or _row_version(row, result) != item.row_version
                    or not _result_is_relevant(result, query.subjects)
                ):
                    raise CollectionPageRejected
                relevant.append((row, result))
            snapshot_version = snapshot.snapshot_version
            expected_collection_ref = snapshot.collection_ref
        else:
            rows = await self._load_initial_rows(context)
            validated = await self._validate_rows(context=context, rows=rows)
            relevant = [
                (row, result)
                for row in rows
                if (result := validated.get(row.id)) is not None
                and _result_is_relevant(result, query.subjects)
            ]
            total = len(relevant)
            snapshot_version = _snapshot_version(relevant)
            expected_collection_ref = self._collection_ref(
                binding=binding,
                snapshot_version=snapshot_version,
            )
            snapshot = ConfirmedResultCollectionSnapshot(
                collection_ref=expected_collection_ref,
                binding=binding,
                snapshot_version=snapshot_version,
                items=tuple(
                    ConfirmedResultCollectionItem(
                        row_id=row.id,
                        row_version=_row_version(row, result),
                    )
                    for row, result in relevant
                ),
            )
            if total > self._page_size:
                self._collection_store.put(snapshot)
            offset = 0
        if offset > total:
            raise CollectionPageRejected
        page = relevant if cursor_state is not None else relevant[: self._page_size]
        candidates = [_candidate(row, result) for row, result in page]
        next_offset = offset + len(page)
        remaining = total - next_offset
        next_cursor = None
        if remaining > 0:
            next_cursor = self._encode_cursor(
                collection_ref=expected_collection_ref,
                binding=binding,
                snapshot_version=snapshot_version,
                next_offset=next_offset,
                total_count=total,
            )
        return GatewayResult(
            status=RetrievalStatus.SUCCEEDED if candidates else RetrievalStatus.EMPTY,
            candidates=tuple(candidates),
            total_count=total,
            snapshot_version=snapshot_version,
            next_cursor=next_cursor,
            collection_ref=expected_collection_ref,
            remaining_count=remaining,
        )

    async def _load_initial_rows(
        self,
        context: AdvisorySecurityContext,
    ) -> list[ScoringResultRow]:
        try:
            rows = list(
                (
                    await self._session.scalars(
                        build_confirmed_result_candidate_select(
                            tenant_id=context.tenant_id,
                            owner_user_id=context.user_id,
                            allowed_scope_ids=context.allowed_scope_ids,
                            classification=context.classification,
                            max_collection_size=self._max_collection_size,
                        )
                    )
                ).all()
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "CONFIRMED_RESULT_QUERY_FAILED",
                "Confirmed results are unavailable.",
            ) from None
        if len(rows) > self._max_collection_size:
            raise RepositoryError(
                "CONFIRMED_RESULT_COLLECTION_TOO_LARGE",
                "Confirmed result collection exceeds its safe validation bound.",
            )
        return rows

    async def _load_page(
        self,
        *,
        context: AdvisorySecurityContext,
        base_filters: tuple[ColumnElement[bool], ...],
        items: tuple[ConfirmedResultCollectionItem, ...],
    ) -> tuple[list[ScoringResultRow], dict[UUID, BaseTierResultV1]]:
        if not items or len(items) > self._page_size:
            raise CollectionPageRejected
        row_ids = tuple(item.row_id for item in items)
        try:
            rows = list(
                (
                    await self._session.scalars(
                        select(ScoringResultRow)
                        .where(*base_filters, ScoringResultRow.id.in_(row_ids))
                        .limit(len(row_ids))
                    )
                ).all()
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "CONFIRMED_RESULT_QUERY_FAILED",
                "Confirmed results are unavailable.",
            ) from None
        if len(rows) != len(row_ids) or {row.id for row in rows} != set(row_ids):
            raise CollectionPageRejected
        validated = await self._validate_rows(context=context, rows=rows)
        return rows, validated

    async def _validate_rows(
        self,
        *,
        context: AdvisorySecurityContext,
        rows: list[ScoringResultRow],
    ) -> dict[UUID, BaseTierResultV1]:
        return await SqlAlchemyScoringRepository(self._session).validate_stored_result_rows(
            tenant_id=context.tenant_id,
            owner_user_id=context.user_id,
            rows=rows,
            allowed_scope_ids=context.allowed_scope_ids,
        )

    def _collection_ref(self, *, binding: str, snapshot_version: str) -> str:
        digest = hmac.new(
            self._cursor_signing_key,
            f"{binding}\x1f{snapshot_version}".encode(),
            hashlib.sha256,
        ).hexdigest()[:40]
        return f"confirmed:{digest}"

    def _encode_cursor(
        self,
        *,
        collection_ref: str,
        binding: str,
        snapshot_version: str,
        next_offset: int,
        total_count: int,
    ) -> str:
        snapshot_digest = snapshot_version.removeprefix("confirmed-")
        body = f"c2.{binding}.{snapshot_digest}.{next_offset:08x}.{total_count:08x}"
        signature = hmac.new(
            self._cursor_signing_key,
            f"{collection_ref}\x1f{body}".encode(),
            hashlib.sha256,
        ).hexdigest()[:32]
        return f"{body}.{signature}"

    def _decode_cursor(
        self,
        *,
        cursor: str,
        collection_ref: str,
        expected_binding: str,
    ) -> _CursorState:
        parts = cursor.split(".")
        if len(parts) != 6 or parts[0] != "c2":
            raise CollectionPageRejected
        _, binding, snapshot_digest, offset_hex, total_hex, sig = parts
        body = ".".join(parts[:-1])
        expected_sig = hmac.new(
            self._cursor_signing_key,
            f"{collection_ref}\x1f{body}".encode(),
            hashlib.sha256,
        ).hexdigest()[:32]
        if binding != expected_binding or not hmac.compare_digest(sig, expected_sig):
            raise CollectionPageRejected
        snapshot_version = f"confirmed-{snapshot_digest}"
        if collection_ref != self._collection_ref(
            binding=binding,
            snapshot_version=snapshot_version,
        ):
            raise CollectionPageRejected
        try:
            state = _CursorState(
                snapshot_version=snapshot_version,
                next_offset=int(offset_hex, 16),
                total_count=int(total_hex, 16),
            )
        except ValueError:
            raise CollectionPageRejected from None
        if (
            state.next_offset <= 0
            or state.next_offset >= state.total_count
            or state.total_count > self._max_collection_size
        ):
            raise CollectionPageRejected
        return state


class SessionFactoryConfirmedResultGateway:
    """Create one read-only session per call while sharing the application snapshot store."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cursor_signing_key: bytes,
        collection_store: ConfirmedResultCollectionStore,
        page_size: int = 50,
        max_collection_size: int = 10_000,
    ) -> None:
        self._session_factory = session_factory
        self._cursor_signing_key = cursor_signing_key
        self._collection_store = collection_store
        self._page_size = page_size
        self._max_collection_size = max_collection_size

    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        async with self._session_factory() as session:
            gateway = SqlAlchemyConfirmedResultGateway(
                session,
                cursor_signing_key=self._cursor_signing_key,
                collection_store=self._collection_store,
                page_size=self._page_size,
                max_collection_size=self._max_collection_size,
            )
            return await gateway.retrieve(
                query,
                context,
                collection_ref=collection_ref,
                cursor=cursor,
            )


def _candidate(row: ScoringResultRow, result: BaseTierResultV1) -> EvidenceCandidate:
    item_summaries: list[str] = []
    claims: list[EvidenceClaim] = []
    for item in result.items:
        if item.availability is ScoreAvailability.AVAILABLE:
            item_summaries.append(
                f"{item.subject} {item.run_label}：最大丢帧数 {item.maximum_dropped_frames}，"
                f"基础档位 {item.base_tier_score}/100"
            )
            identity = hashlib.sha256(f"{item.subject}\x1f{item.run_label}".encode()).hexdigest()[
                :20
            ]
            if len(claims) + 2 <= _MAX_CONFIRMED_CLAIMS:
                claims.extend(
                    [
                        EvidenceClaim(
                            key=f"ag23.{identity}.maximum_dropped_frames",
                            value=str(item.maximum_dropped_frames),
                            unit="frames",
                        ),
                        EvidenceClaim(
                            key=f"ag23.{identity}.base_tier_score",
                            value=str(item.base_tier_score),
                            unit="points",
                        ),
                    ]
                )
        else:
            item_summaries.append(f"{item.subject} {item.run_label}：基础档位不可用")
    limitation = f"。{result.limitation}。"
    summary_budget = _MAX_CONFIRMED_SUMMARY_CHARS - len(limitation)
    item_summary = "；".join(item_summaries)
    if len(item_summary) > summary_budget:
        item_summary = item_summary[: max(1, summary_budget - 1)] + "…"
    summary = item_summary + limitation
    return EvidenceCandidate(
        source_type=AdvisorySourceType.CONFIRMED_RESULT,
        source_ref=f"confirmed-{row.id}",
        title=result.title,
        summary=summary,
        locator_value=f"result:{result.result_id}",
        retrieved_at=row.created_at,
        claims=tuple(claims),
    )


def _empty_gateway(snapshot: str) -> GatewayResult:
    safe_snapshot = re.sub(r"[^a-z0-9-]", "-", snapshot.casefold())
    return GatewayResult(
        status=RetrievalStatus.EMPTY,
        candidates=(),
        total_count=0,
        snapshot_version=safe_snapshot,
    )


def _collection_binding(
    query: IntelligentAnswerQuery,
    context: AdvisorySecurityContext,
) -> str:
    material = "\x1f".join(
        (
            str(context.tenant_id),
            str(context.user_id),
            *sorted(str(item) for item in context.allowed_scope_ids),
            context.classification,
            query.turn_ref,
            query.conversation_id,
            *sorted(item.casefold() for item in query.subjects),
        )
    )
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def _result_is_relevant(
    result: BaseTierResultV1,
    requested_subjects: list[str],
) -> bool:
    requested = {item.casefold() for item in requested_subjects}
    return not requested or bool(
        requested.intersection(item.subject.casefold() for item in result.items)
    )


def _row_version(row: ScoringResultRow, result: BaseTierResultV1) -> str:
    material = "\x1f".join(
        (
            str(row.id),
            row.created_at.astimezone(UTC).isoformat(),
            row.request_fingerprint,
            row.calculation_hash,
            result.result_id,
        )
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _snapshot_version(
    rows: list[tuple[ScoringResultRow, BaseTierResultV1]],
) -> str:
    if not rows:
        return "confirmed-empty"
    material = "\x1e".join(_row_version(row, result) for row, result in rows)
    return f"confirmed-{hashlib.sha256(material.encode()).hexdigest()[:32]}"

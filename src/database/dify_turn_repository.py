"""PostgreSQL adapter for formal Dify turn/result associations."""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import DifyOrchestrationTurnRow
from imaging_domain.formal_persistence import DifyTurnRecord
from imaging_domain.persistence import EntityNotFoundError, RepositoryError


class SqlAlchemyDifyTurnRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def register(self, *, record: DifyTurnRecord) -> DifyTurnRecord:
        existing = await self._session.scalar(
            select(DifyOrchestrationTurnRow).where(
                DifyOrchestrationTurnRow.tenant_id == record.tenant_id,
                DifyOrchestrationTurnRow.turn_ref == record.turn_ref,
            )
        )
        if existing is not None:
            resolved = _record(existing)
            if not _same_identity(resolved, record):
                raise RepositoryError("DIFY_TURN_CONFLICT", "Dify turn binding conflicts.")
            return resolved
        self._session.add(
            DifyOrchestrationTurnRow(
                id=record.id,
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                permission_scope_id=record.permission_scope_id,
                conversation_id=record.conversation_id,
                user_message_id=record.user_message_id,
                assistant_message_id=record.assistant_message_id,
                turn_ref=record.turn_ref,
                conversation_ref=record.conversation_ref,
                classification=record.classification,
                status=record.status,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError:
            raise RepositoryError("DIFY_TURN_CONFLICT", "Dify turn binding conflicts.") from None
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Dify turn could not be persisted."
            ) from None
        return record

    async def begin_dispatch(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
    ) -> bool:
        try:
            row_id = await self._session.scalar(
                update(DifyOrchestrationTurnRow)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.status == "pending",
                )
                .values(status="dispatching")
                .returning(DifyOrchestrationTurnRow.id)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Dify turn could not be persisted."
            ) from None
        return row_id is not None

    async def latest_provider_conversation(
        self, *, tenant_id: UUID, owner_user_id: UUID, conversation_id: UUID
    ) -> str | None:
        try:
            return await self._session.scalar(
                select(DifyOrchestrationTurnRow.provider_conversation_id)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.status == "completed",
                    DifyOrchestrationTurnRow.provider_conversation_id.is_not(None),
                )
                .order_by(
                    DifyOrchestrationTurnRow.updated_at.desc(),
                    DifyOrchestrationTurnRow.id.desc(),
                )
                .limit(1)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_QUERY_FAILED", "Dify context is unavailable."
            ) from None

    async def get_for_context(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
    ) -> DifyTurnRecord:
        try:
            row = await self._session.scalar(
                select(DifyOrchestrationTurnRow).where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_ref == conversation_ref,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                )
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_QUERY_FAILED", "Dify context is unavailable."
            ) from None
        if row is None:
            raise EntityNotFoundError
        return _record(row)

    async def bind_result(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> DifyTurnRecord:
        try:
            row = await self._session.scalar(
                update(DifyOrchestrationTurnRow)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_ref == conversation_ref,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.status == "dispatching",
                    DifyOrchestrationTurnRow.result_id.is_(None),
                    DifyOrchestrationTurnRow.run_status_job_id.is_(None),
                )
                .values(
                    source_capability=source_capability,
                    query_intent=query_intent,
                    result_id=result_id,
                )
                .returning(DifyOrchestrationTurnRow)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_RESULT_BINDING_FAILED", "Dify result binding failed."
            ) from None
        if row is None:
            raise EntityNotFoundError
        return _record(row)

    async def bind_run_status(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        job_id: UUID,
    ) -> DifyTurnRecord:
        try:
            row = await self._session.scalar(
                update(DifyOrchestrationTurnRow)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_ref == conversation_ref,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.status == "dispatching",
                    DifyOrchestrationTurnRow.result_id.is_(None),
                    DifyOrchestrationTurnRow.run_status_job_id.is_(None),
                )
                .values(
                    source_capability="context_read",
                    query_intent="run_status",
                    run_status_job_id=job_id,
                )
                .returning(DifyOrchestrationTurnRow)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_RESULT_BINDING_FAILED", "Dify result binding failed."
            ) from None
        if row is None:
            raise EntityNotFoundError
        return _record(row)

    async def validate_result_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> bool:
        try:
            value = await self._session.scalar(
                select(DifyOrchestrationTurnRow.id).where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.source_capability == source_capability,
                    DifyOrchestrationTurnRow.query_intent == query_intent,
                    DifyOrchestrationTurnRow.result_id == result_id,
                    DifyOrchestrationTurnRow.status == "dispatching",
                )
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_RESULT_BINDING_FAILED", "Dify result binding failed."
            ) from None
        return value is not None

    async def validate_run_status_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        job_id: UUID,
    ) -> bool:
        try:
            value = await self._session.scalar(
                select(DifyOrchestrationTurnRow.id).where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.source_capability == "context_read",
                    DifyOrchestrationTurnRow.query_intent == "run_status",
                    DifyOrchestrationTurnRow.run_status_job_id == job_id,
                    DifyOrchestrationTurnRow.status == "dispatching",
                )
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_RESULT_BINDING_FAILED", "Dify result binding failed."
            ) from None
        return value is not None

    async def complete(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        provider_conversation_id: str,
        provider_message_id: str,
        provider_task_id: str,
    ) -> None:
        try:
            row_id = await self._session.scalar(
                update(DifyOrchestrationTurnRow)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.status == "dispatching",
                )
                .values(
                    status="completed",
                    provider_conversation_id=provider_conversation_id,
                    provider_message_id=provider_message_id,
                    provider_task_id=provider_task_id,
                )
                .returning(DifyOrchestrationTurnRow.id)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Dify turn could not be persisted."
            ) from None
        if row_id is None:
            raise EntityNotFoundError

    async def fail(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
    ) -> bool:
        try:
            row_id = await self._session.scalar(
                update(DifyOrchestrationTurnRow)
                .where(
                    DifyOrchestrationTurnRow.tenant_id == tenant_id,
                    DifyOrchestrationTurnRow.owner_user_id == owner_user_id,
                    DifyOrchestrationTurnRow.conversation_id == conversation_id,
                    DifyOrchestrationTurnRow.turn_ref == turn_ref,
                    DifyOrchestrationTurnRow.status == "dispatching",
                )
                .values(status="failed")
                .returning(DifyOrchestrationTurnRow.id)
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Dify turn could not be persisted."
            ) from None
        return row_id is not None


def _record(row: DifyOrchestrationTurnRow) -> DifyTurnRecord:
    return DifyTurnRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        permission_scope_id=row.permission_scope_id,
        conversation_id=row.conversation_id,
        user_message_id=row.user_message_id,
        assistant_message_id=row.assistant_message_id,
        turn_ref=row.turn_ref,
        conversation_ref=row.conversation_ref,
        classification=row.classification,
        status=row.status,
        source_capability=row.source_capability,
        query_intent=row.query_intent,
        result_id=row.result_id,
        run_status_job_id=row.run_status_job_id,
        provider_conversation_id=row.provider_conversation_id,
        provider_message_id=row.provider_message_id,
        provider_task_id=row.provider_task_id,
    )


def _same_identity(left: DifyTurnRecord, right: DifyTurnRecord) -> bool:
    return (
        left.id,
        left.tenant_id,
        left.owner_user_id,
        left.permission_scope_id,
        left.conversation_id,
        left.user_message_id,
        left.assistant_message_id,
        left.turn_ref,
        left.conversation_ref,
        left.classification,
    ) == (
        right.id,
        right.tenant_id,
        right.owner_user_id,
        right.permission_scope_id,
        right.conversation_id,
        right.user_message_id,
        right.assistant_message_id,
        right.turn_ref,
        right.conversation_ref,
        right.classification,
    )

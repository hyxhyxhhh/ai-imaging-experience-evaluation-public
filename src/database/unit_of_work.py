"""Short explicit transaction boundary with atomic outbox writes."""

from types import TracebackType
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database.dify_turn_repository import SqlAlchemyDifyTurnRepository
from database.feishu_outbound_repository import SqlAlchemyFeishuOutboundRepository
from database.feishu_repository import SqlAlchemyFeishuIngressRepository
from database.models import OutboxEventRow
from database.repositories import (
    SqlAlchemyConversationRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyPrincipalRepository,
    SqlAlchemyPublicEventRepository,
    SqlAlchemyTenantRepository,
)
from database.scoring_repository import SqlAlchemyScoringRepository
from imaging_domain.persistence import RepositoryError


class SqlAlchemyUnitOfWork:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self.session: AsyncSession | None = None
        self.tenants: SqlAlchemyTenantRepository
        self.principals: SqlAlchemyPrincipalRepository
        self.conversations: SqlAlchemyConversationRepository
        self.jobs: SqlAlchemyJobRepository
        self.events: SqlAlchemyPublicEventRepository
        self.scoring: SqlAlchemyScoringRepository
        self.dify_turns: SqlAlchemyDifyTurnRepository
        self.feishu: SqlAlchemyFeishuIngressRepository
        self.feishu_outbound: SqlAlchemyFeishuOutboundRepository

    async def __aenter__(self) -> "SqlAlchemyUnitOfWork":
        self.session = self._session_factory()
        await self.session.begin()
        self.tenants = SqlAlchemyTenantRepository(self.session)
        self.principals = SqlAlchemyPrincipalRepository(self.session)
        self.conversations = SqlAlchemyConversationRepository(self.session)
        self.jobs = SqlAlchemyJobRepository(self.session)
        self.events = SqlAlchemyPublicEventRepository(self.session)
        self.scoring = SqlAlchemyScoringRepository(self.session)
        self.dify_turns = SqlAlchemyDifyTurnRepository(self.session)
        self.feishu = SqlAlchemyFeishuIngressRepository(self.session)
        self.feishu_outbound = SqlAlchemyFeishuOutboundRepository(self.session)
        return self

    async def add_outbox_event(
        self,
        *,
        event_id: UUID | None = None,
        tenant_id: UUID,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, object],
    ) -> UUID:
        if self.session is None:
            raise RuntimeError("unit of work is not active")
        resolved_event_id = event_id or uuid4()
        self.session.add(
            OutboxEventRow(
                id=resolved_event_id,
                tenant_id=tenant_id,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                event_type=event_type,
                payload_json=payload,
            )
        )
        try:
            await self.session.flush()
        except SQLAlchemyError:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from None
        return resolved_event_id

    async def commit(self) -> None:
        if self.session is None:
            raise RuntimeError("unit of work is not active")
        try:
            await self.session.commit()
        except SQLAlchemyError:
            await self.session.rollback()
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from None

    async def rollback(self) -> None:
        if self.session is not None:
            await self.session.rollback()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self.session is None:
            return
        if exc_type is not None or self.session.in_transaction():
            await self.session.rollback()
        await self.session.close()
        self.session = None

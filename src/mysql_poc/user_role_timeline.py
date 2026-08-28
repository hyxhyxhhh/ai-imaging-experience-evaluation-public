"""MySQL guard-row implementation of PostgreSQL's active user-role exclusion rule."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import String, and_, exists, select, update
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from imaging_domain.persistence import RepositoryError
from mysql_poc.models import BinaryUUID, MySQLPocBase


class UserRoleTimelineGuard(MySQLPocBase):
    __tablename__ = "imaging_ai_phase3_user_role_timeline_guards"
    tenant_id: Mapped[UUID] = mapped_column(BinaryUUID(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(BinaryUUID(), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(BinaryUUID(), primary_key=True)
    permission_scope_id: Mapped[UUID] = mapped_column(BinaryUUID(), primary_key=True)


class MySQLUserRoleTimelineRow(MySQLPocBase):
    __tablename__ = "imaging_ai_phase3_user_roles"
    id: Mapped[UUID] = mapped_column(BinaryUUID(), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    user_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    role_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")


@dataclass(frozen=True, slots=True)
class UserRoleTimelineRecord:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    role_id: UUID
    permission_scope_id: UUID
    valid_from: datetime
    valid_to: datetime | None
    status: str


def _db_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise RepositoryError("INVALID_USER_ROLE_RANGE", "timestamp must include a timezone.")
    return value.astimezone(UTC).replace(tzinfo=None)


class MySQLUserRoleTimelineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, *, record: UserRoleTimelineRecord) -> None:
        start, end = (
            _db_time(record.valid_from),
            None if record.valid_to is None else _db_time(record.valid_to),
        )
        if end is not None and end <= start:
            raise RepositoryError("INVALID_USER_ROLE_RANGE", "valid_to must be after valid_from.")
        await self._lock_guard(record)
        if record.status == "active" and await self._overlaps(record, start=start, end=end):
            raise RepositoryError("USER_ROLE_ACTIVE_OVERLAP", "active user-role interval overlaps.")
        row = await self._session.get(MySQLUserRoleTimelineRow, record.id)
        values = {
            "tenant_id": record.tenant_id,
            "user_id": record.user_id,
            "role_id": record.role_id,
            "permission_scope_id": record.permission_scope_id,
            "valid_from": start,
            "valid_to": end,
            "status": record.status,
        }
        if row is None:
            self._session.add(MySQLUserRoleTimelineRow(id=record.id, **values))
        else:
            await self._session.execute(
                update(MySQLUserRoleTimelineRow)
                .where(MySQLUserRoleTimelineRow.id == record.id)
                .values(**values)
            )

    async def revoke(self, *, record_id: UUID) -> bool:
        row = await self._session.get(MySQLUserRoleTimelineRow, record_id)
        if row is None:
            return False
        record = _record(row)
        await self._lock_guard(record)
        await self._session.execute(
            update(MySQLUserRoleTimelineRow)
            .where(MySQLUserRoleTimelineRow.id == record_id)
            .values(status="revoked")
        )
        return True

    async def _lock_guard(self, record: UserRoleTimelineRecord) -> None:
        values = {
            key: getattr(record, key)
            for key in ("tenant_id", "user_id", "role_id", "permission_scope_id")
        }
        await self._session.execute(
            mysql_insert(UserRoleTimelineGuard).values(**values).prefix_with("IGNORE")
        )
        await self._session.scalar(
            select(UserRoleTimelineGuard)
            .where(
                and_(
                    *(getattr(UserRoleTimelineGuard, key) == value for key, value in values.items())
                )
            )
            .with_for_update()
        )

    async def _overlaps(
        self, record: UserRoleTimelineRecord, *, start: datetime, end: datetime | None
    ) -> bool:
        predicates = [
            getattr(MySQLUserRoleTimelineRow, key) == getattr(record, key)
            for key in ("tenant_id", "user_id", "role_id", "permission_scope_id")
        ]
        predicates += [
            MySQLUserRoleTimelineRow.id != record.id,
            MySQLUserRoleTimelineRow.status == "active",
            MySQLUserRoleTimelineRow.valid_to.is_(None)
            | (MySQLUserRoleTimelineRow.valid_to > start),
        ]
        if end is not None:
            predicates.append(MySQLUserRoleTimelineRow.valid_from < end)
        return bool(await self._session.scalar(select(exists().where(and_(*predicates)))))


def _record(row: MySQLUserRoleTimelineRow) -> UserRoleTimelineRecord:
    return UserRoleTimelineRecord(
        row.id,
        row.tenant_id,
        row.user_id,
        row.role_id,
        row.permission_scope_id,
        row.valid_from.replace(tzinfo=UTC),
        None if row.valid_to is None else row.valid_to.replace(tzinfo=UTC),
        row.status,
    )

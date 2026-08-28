"""MySQL-only guard lease primitive for Phase 3A.

The caller must make any protected write conditional on the returned fencing
token.  This module deliberately has no import path from the PostgreSQL runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import BigInteger, CheckConstraint, String, and_, func, select, text, update
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from imaging_domain.persistence import RepositoryError
from mysql_poc.models import MySQLPocBase

_MAX_LEASE_DURATION = timedelta(days=1)


class MySQLGuardLeaseRow(MySQLPocBase):
    __tablename__ = "imaging_ai_phase3_guard_leases"
    __table_args__ = (
        CheckConstraint("fencing_token >= 0", name="phase3_guard_fencing_nonnegative"),
        CheckConstraint(
            "(lease_owner IS NULL AND lease_expires_at IS NULL) "
            "OR (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="phase3_guard_lease_pair",
        ),
    )

    lock_namespace: Mapped[str] = mapped_column(String(64), primary_key=True)
    business_key: Mapped[str] = mapped_column(String(191), primary_key=True)
    lease_owner: Mapped[str | None] = mapped_column(String(120))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


@dataclass(frozen=True, slots=True)
class GuardLease:
    namespace: str
    business_key: str
    owner: str
    fencing_token: int
    expires_at: datetime


def _validate_text(value: str, *, field: str, maximum: int) -> None:
    if not value or len(value) > maximum:
        raise RepositoryError("INVALID_GUARD_LEASE_REQUEST", f"{field} is invalid.")


def _validate_duration(duration: timedelta) -> int:
    if duration <= timedelta(0) or duration > _MAX_LEASE_DURATION:
        raise RepositoryError("INVALID_GUARD_LEASE_REQUEST", "lease duration is invalid.")
    return int(duration.total_seconds() * 1_000_000)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class MySQLGuardLeaseRepository:
    """Atomic MySQL acquire/renew/release operations under READ COMMITTED."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def acquire(
        self,
        *,
        namespace: str,
        business_key: str,
        owner: str,
        lease_duration: timedelta,
    ) -> GuardLease | None:
        _validate_text(namespace, field="namespace", maximum=64)
        _validate_text(business_key, field="business key", maximum=191)
        _validate_text(owner, field="lease owner", maximum=120)
        microseconds = _validate_duration(lease_duration)
        await self._session.execute(
            mysql_insert(MySQLGuardLeaseRow)
            .values(lock_namespace=namespace, business_key=business_key)
            .prefix_with("IGNORE")
        )
        result = await self._session.execute(
            text(
                "UPDATE imaging_ai_phase3_guard_leases "
                "SET lease_owner = :owner, "
                "lease_expires_at = DATE_ADD(UTC_TIMESTAMP(6), "
                "INTERVAL :lease_microseconds MICROSECOND), "
                "fencing_token = fencing_token + 1, updated_at = UTC_TIMESTAMP(6) "
                "WHERE lock_namespace = :namespace AND business_key = :business_key "
                "AND (lease_owner IS NULL OR lease_expires_at <= UTC_TIMESTAMP(6))"
            ),
            {
                "namespace": namespace,
                "business_key": business_key,
                "owner": owner,
                "lease_microseconds": microseconds,
            },
        )
        if _rowcount(result) == 0:
            return None
        return await self._current(namespace=namespace, business_key=business_key, owner=owner)

    async def renew(self, *, lease: GuardLease, lease_duration: timedelta) -> GuardLease | None:
        microseconds = _validate_duration(lease_duration)
        result = await self._session.execute(
            text(
                "UPDATE imaging_ai_phase3_guard_leases "
                "SET lease_expires_at = DATE_ADD(UTC_TIMESTAMP(6), "
                "INTERVAL :lease_microseconds MICROSECOND), updated_at = UTC_TIMESTAMP(6) "
                "WHERE lock_namespace = :namespace AND business_key = :business_key "
                "AND lease_owner = :owner AND fencing_token = :fencing_token "
                "AND lease_expires_at > UTC_TIMESTAMP(6)"
            ),
            {
                "namespace": lease.namespace,
                "business_key": lease.business_key,
                "owner": lease.owner,
                "fencing_token": lease.fencing_token,
                "lease_microseconds": microseconds,
            },
        )
        if _rowcount(result) == 0:
            return None
        return await self._current(
            namespace=lease.namespace, business_key=lease.business_key, owner=lease.owner
        )

    async def release(self, *, lease: GuardLease) -> bool:
        result = await self._session.execute(
            text(
                "UPDATE imaging_ai_phase3_guard_leases "
                "SET lease_owner = NULL, lease_expires_at = NULL, updated_at = UTC_TIMESTAMP(6) "
                "WHERE lock_namespace = :namespace AND business_key = :business_key "
                "AND lease_owner = :owner AND fencing_token = :fencing_token "
                "AND lease_expires_at > UTC_TIMESTAMP(6)"
            ),
            {
                "namespace": lease.namespace,
                "business_key": lease.business_key,
                "owner": lease.owner,
                "fencing_token": lease.fencing_token,
            },
        )
        return _rowcount(result) == 1

    async def fenced_touch(self, *, lease: GuardLease) -> bool:
        """A representative protected write; stale holders cannot update this row."""
        result = await self._session.execute(
            update(MySQLGuardLeaseRow)
            .where(
                and_(
                    MySQLGuardLeaseRow.lock_namespace == lease.namespace,
                    MySQLGuardLeaseRow.business_key == lease.business_key,
                    MySQLGuardLeaseRow.lease_owner == lease.owner,
                    MySQLGuardLeaseRow.fencing_token == lease.fencing_token,
                    MySQLGuardLeaseRow.lease_expires_at > func.utc_timestamp(6),
                )
            )
            .values(updated_at=func.utc_timestamp(6))
        )
        return _rowcount(result) == 1

    async def _current(self, *, namespace: str, business_key: str, owner: str) -> GuardLease:
        row = await self._session.scalar(
            select(MySQLGuardLeaseRow).where(
                MySQLGuardLeaseRow.lock_namespace == namespace,
                MySQLGuardLeaseRow.business_key == business_key,
                MySQLGuardLeaseRow.lease_owner == owner,
            )
        )
        if row is None or row.lease_expires_at is None:
            raise RepositoryError("GUARD_LEASE_STATE_INVALID", "Guard lease state is invalid.")
        return GuardLease(
            namespace=namespace,
            business_key=business_key,
            owner=owner,
            fencing_token=row.fencing_token,
            expires_at=_utc(row.lease_expires_at),
        )


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", -1))

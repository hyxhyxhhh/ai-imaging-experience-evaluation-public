"""Autonomous, bounded polling of committed Feishu projection and delivery facts."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from imaging_domain.feishu_outbound import FeishuCardDispatcher, FeishuCardProjector
from imaging_domain.feishu_outbound_persistence import FeishuOutboundUnitOfWorkFactory
from imaging_domain.persistence import RepositoryError

FEISHU_OUTBOUND_REPOSITORY_RETRY_BUDGET = 3
FEISHU_OUTBOUND_REPOSITORY_RETRY_BASE_SECONDS = 0.1
FEISHU_OUTBOUND_REPOSITORY_RETRY_MAX_SECONDS = 1.0
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FeishuWorkerCycleResult:
    projected: int = 0
    dispatched: int = 0
    discovered: int = 0
    claimed: int = 0
    skipped: int = 0
    backlog_depth: int = 0
    oldest_projectable_age_seconds: float | None = None
    projection_duration_seconds: float = 0.0
    dispatch_duration_seconds: float = 0.0


class FeishuOutboundWorker:
    """Drive Round 2 components without scanning or executing formal commands."""

    def __init__(
        self,
        uow_factory: FeishuOutboundUnitOfWorkFactory,
        projector: FeishuCardProjector,
        dispatcher: FeishuCardDispatcher,
        *,
        enabled: bool,
        batch_size: int = 20,
        poll_interval_seconds: float = 0.5,
        repository_retry_budget: int = FEISHU_OUTBOUND_REPOSITORY_RETRY_BUDGET,
        repository_retry_base_seconds: float = (FEISHU_OUTBOUND_REPOSITORY_RETRY_BASE_SECONDS),
        repository_retry_max_seconds: float = FEISHU_OUTBOUND_REPOSITORY_RETRY_MAX_SECONDS,
    ) -> None:
        if not 1 <= batch_size <= 100:
            raise ValueError("Feishu worker batch size is invalid")
        if not 0.05 <= poll_interval_seconds <= 60.0:
            raise ValueError("Feishu worker poll interval is invalid")
        if not 0 <= repository_retry_budget <= 10:
            raise ValueError("Feishu worker repository retry budget is invalid")
        if not 0.01 <= repository_retry_base_seconds <= 5.0:
            raise ValueError("Feishu worker repository retry base is invalid")
        if not repository_retry_base_seconds <= repository_retry_max_seconds <= 30.0:
            raise ValueError("Feishu worker repository retry maximum is invalid")
        self._uow_factory = uow_factory
        self._projector = projector
        self._dispatcher = dispatcher
        self._enabled = enabled
        self._batch_size = batch_size
        self._poll_interval_seconds = poll_interval_seconds
        self._repository_retry_budget = repository_retry_budget
        self._repository_retry_base_seconds = repository_retry_base_seconds
        self._repository_retry_max_seconds = repository_retry_max_seconds
        self._projection_wake = asyncio.Event()
        self._dispatch_wake = asyncio.Event()

    def wake(self) -> None:
        """Wake both loops; their UoWs can observe only committed durable facts."""

        self._projection_wake.set()
        self._dispatch_wake.set()

    async def run_once(self) -> FeishuWorkerCycleResult:
        if not self._enabled:
            return FeishuWorkerCycleResult()
        projection, dispatch = await asyncio.gather(
            self.run_projection_once(),
            self.run_dispatch_once(),
        )
        if projection.projected and not dispatch.dispatched:
            dispatch = await self.run_dispatch_once()
        return FeishuWorkerCycleResult(
            projected=projection.projected,
            dispatched=dispatch.dispatched,
            discovered=projection.discovered,
            claimed=projection.claimed,
            skipped=projection.skipped,
            backlog_depth=projection.backlog_depth,
            oldest_projectable_age_seconds=(projection.oldest_projectable_age_seconds),
            projection_duration_seconds=projection.projection_duration_seconds,
            dispatch_duration_seconds=dispatch.dispatch_duration_seconds,
        )

    async def run_projection_once(self) -> FeishuWorkerCycleResult:
        if not self._enabled:
            return FeishuWorkerCycleResult()
        cycle_started = monotonic()
        async with self._uow_factory() as uow:
            ingress_ids = await uow.feishu_outbound.list_projectable_ingress_ids(
                limit=self._batch_size
            )
            backlog = await uow.feishu_outbound.inspect_projectable_backlog()
            await uow.commit()
        claimed = 0
        projected = 0
        skipped = 0
        for ingress_id in ingress_ids:
            projection_started = monotonic()
            async with self._uow_factory() as uow:
                if not await uow.feishu_outbound.claim_projectable_ingress(ingress_id=ingress_id):
                    skipped += 1
                    await uow.commit()
                    continue
                claimed += 1
                delivery = await self._projector.project_claimed_ingress(
                    uow=uow,
                    ingress_id=ingress_id,
                )
                await uow.commit()
            if delivery is not None:
                projected += 1
            _LOGGER.info(
                "FEISHU_OUTBOUND_PROJECTION_COMPLETED duration_seconds=%.6f created_delivery=%s",
                monotonic() - projection_started,
                delivery is not None,
            )
        duration = monotonic() - cycle_started
        oldest_age = None
        if backlog.oldest_received_at is not None:
            oldest_age = max(
                0.0,
                (datetime.now(UTC) - backlog.oldest_received_at).total_seconds(),
            )
        result = FeishuWorkerCycleResult(
            projected=projected,
            discovered=len(ingress_ids),
            claimed=claimed,
            skipped=skipped,
            backlog_depth=backlog.depth,
            oldest_projectable_age_seconds=oldest_age,
            projection_duration_seconds=duration,
        )
        _LOGGER.info(
            "FEISHU_OUTBOUND_PROJECTION_CYCLE_COMPLETED duration_seconds=%.6f "
            "backlog_depth=%d oldest_age_seconds=%s discovered=%d claimed=%d "
            "projected=%d skipped=%d",
            duration,
            backlog.depth,
            None if oldest_age is None else round(oldest_age, 6),
            len(ingress_ids),
            claimed,
            projected,
            skipped,
        )
        return result

    async def run_dispatch_once(self) -> FeishuWorkerCycleResult:
        if not self._enabled:
            return FeishuWorkerCycleResult()
        cycle_started = monotonic()
        dispatched = 0
        for _ in range(self._batch_size):
            if await self._dispatcher.dispatch_once() is None:
                break
            dispatched += 1
        duration = monotonic() - cycle_started
        _LOGGER.info(
            "FEISHU_OUTBOUND_DISPATCH_CYCLE_COMPLETED duration_seconds=%.6f dispatched=%d",
            duration,
            dispatched,
        )
        return FeishuWorkerCycleResult(
            dispatched=dispatched,
            dispatch_duration_seconds=duration,
        )

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Supervise independent projection and delivery loops until shutdown."""

        if not self._enabled:
            return
        tasks = (
            asyncio.create_task(
                self._run_component_forever(
                    stop,
                    wake=self._projection_wake,
                    operation=self.run_projection_once,
                ),
                name="feishu-projector-worker",
            ),
            asyncio.create_task(
                self._run_component_forever(
                    stop,
                    wake=self._dispatch_wake,
                    operation=self.run_dispatch_once,
                ),
                name="feishu-delivery-dispatcher",
            ),
        )
        try:
            done, pending = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_EXCEPTION,
            )
            failure = next(
                (task.exception() for task in done if task.exception() is not None),
                None,
            )
            if failure is not None:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                raise failure
            await asyncio.gather(*pending)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_component_forever(
        self,
        stop: asyncio.Event,
        *,
        wake: asyncio.Event,
        operation: Callable[[], Awaitable[FeishuWorkerCycleResult]],
    ) -> None:
        retryable_failures = 0
        while not stop.is_set():
            wake.clear()
            try:
                await operation()
            except RepositoryError as exc:
                if not exc.retryable:
                    raise
                retryable_failures += 1
                if retryable_failures > self._repository_retry_budget:
                    raise
                backoff_seconds = min(
                    self._repository_retry_base_seconds * (2 ** (retryable_failures - 1)),
                    self._repository_retry_max_seconds,
                )
                _LOGGER.warning(
                    "FEISHU_OUTBOUND_REPOSITORY_RETRY code=%s retry_count=%d delay_seconds=%.6f",
                    exc.code,
                    retryable_failures,
                    backoff_seconds,
                )
                await self._wait_for_signal(
                    stop,
                    wake=wake,
                    timeout=backoff_seconds,
                )
                continue
            retryable_failures = 0
            await self._wait_for_signal(
                stop,
                wake=wake,
                timeout=self._poll_interval_seconds,
            )

    async def _wait_for_signal(
        self,
        stop: asyncio.Event,
        *,
        wake: asyncio.Event,
        timeout: float,
    ) -> None:
        """Wait for stop/wake without making bounded backoff delay shutdown."""

        if stop.is_set() or wake.is_set():
            return
        stop_task = asyncio.create_task(stop.wait())
        wake_task = asyncio.create_task(wake.wait())
        tasks = (stop_task, wake_task)
        try:
            await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

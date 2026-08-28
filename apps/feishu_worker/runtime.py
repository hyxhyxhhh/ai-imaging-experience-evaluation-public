"""Composition root for the independent Feishu long-connection worker."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import CancelledError as FutureCancelledError
from concurrent.futures import Future
from typing import cast

from sqlalchemy.ext.asyncio import AsyncEngine

from apps.feishu_worker.config import FeishuWorkerSettings
from database.session import create_database_engine, create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.feishu_outbound import FeishuCardDispatcher, FeishuCardProjector
from imaging_domain.feishu_outbound_persistence import FeishuOutboundUnitOfWorkFactory
from imaging_domain.feishu_persistence import FeishuInboundUnitOfWorkFactory
from imaging_domain.feishu_service import FeishuInboundService
from imaging_domain.feishu_worker import FeishuOutboundWorker
from mysql_runtime.feishu_unit_of_work import (
    create_mysql_runtime_feishu_outbound_uow_factory,
)
from mysql_runtime.session import create_mysql_runtime_engine
from mysql_runtime.unit_of_work import create_mysql_runtime_formal_uow_factory
from provider_adapters.feishu_sdk import (
    AsyncioThreadBridge,
    FeishuBlockingLifecycle,
    FeishuSdkRuntimeError,
    LarkSdkBindings,
    OfficialFeishuCardClient,
    OfficialFeishuMessageCallback,
    build_lark_event_handler,
    build_lark_rest_client,
    build_lark_ws_client,
    load_lark_sdk_bindings,
)

FEISHU_WORKER_EXIT_WS_STOPPED = 20
FEISHU_WORKER_EXIT_WS_FAILED = 21
FEISHU_WORKER_EXIT_OUTBOUND_STOPPED = 22
FEISHU_WORKER_EXIT_OUTBOUND_FAILED = 23
FEISHU_WORKER_RUNTIME_EXIT_CODES = {
    "FEISHU_WS_CLIENT_STOPPED": FEISHU_WORKER_EXIT_WS_STOPPED,
    "FEISHU_WS_CLIENT_FAILED": FEISHU_WORKER_EXIT_WS_FAILED,
    "FEISHU_OUTBOUND_WORKER_STOPPED": FEISHU_WORKER_EXIT_OUTBOUND_STOPPED,
    "FEISHU_OUTBOUND_WORKER_FAILED": FEISHU_WORKER_EXIT_OUTBOUND_FAILED,
}


class FeishuWorkerRuntime:
    """Own the SDK lifecycle without importing it into Web/formal applications."""

    def __init__(
        self,
        *,
        enabled: bool,
        bridge: AsyncioThreadBridge | None = None,
        lifecycle: FeishuBlockingLifecycle | None = None,
        outbound_worker: FeishuOutboundWorker | None = None,
        engine: AsyncEngine | None = None,
    ) -> None:
        self.enabled = enabled
        self._bridge = bridge
        self._lifecycle = lifecycle
        self._outbound_worker = outbound_worker
        self._engine = engine

    def run(self) -> None:
        """Supervise the blocking SDK client and the asynchronous outbound worker."""

        if not self.enabled:
            return
        if self._bridge is None or self._lifecycle is None or self._engine is None:
            raise FeishuSdkRuntimeError("FEISHU_WORKER_RUNTIME_INVALID")
        lifecycle = self._lifecycle
        self._bridge.start()
        stop = asyncio.Event()
        worker_future: Future[None] | None = None
        if self._outbound_worker is not None:
            worker_future = self._bridge.submit(self._outbound_worker.run_forever(stop))
        lifecycle_done = threading.Event()
        lifecycle_failed = threading.Event()

        def run_lifecycle() -> None:
            try:
                lifecycle.start()
            except Exception:
                lifecycle_failed.set()
            finally:
                lifecycle_done.set()

        lifecycle_thread = threading.Thread(
            target=run_lifecycle,
            name="feishu-ws-lifecycle",
            daemon=True,
        )
        lifecycle_thread.start()
        failure_code = "FEISHU_WS_CLIENT_STOPPED"
        try:
            failure_code = _supervise_runtime(
                lifecycle_done=lifecycle_done,
                lifecycle_failed=lifecycle_failed,
                worker_future=worker_future,
            )
        finally:
            try:
                self._bridge.call(
                    _shutdown_worker(
                        stop,
                        worker_future,
                        self._outbound_worker,
                        self._engine,
                    ),
                    timeout=2.0,
                )
            except Exception:
                if worker_future is not None:
                    worker_future.cancel()
            finally:
                self._bridge.close()
        raise FeishuSdkRuntimeError(failure_code) from None


def _supervise_runtime(
    *,
    lifecycle_done: threading.Event,
    lifecycle_failed: threading.Event,
    worker_future: Future[None] | None,
) -> str:
    """Return a fixed process-failure code; never expose SDK or database errors."""

    while True:
        if worker_future is not None and worker_future.done():
            try:
                worker_future.result()
            except FutureCancelledError:
                return "FEISHU_OUTBOUND_WORKER_STOPPED"
            except Exception:
                return "FEISHU_OUTBOUND_WORKER_FAILED"
            return "FEISHU_OUTBOUND_WORKER_STOPPED"
        if lifecycle_done.wait(timeout=0.05):
            if lifecycle_failed.is_set():
                return "FEISHU_WS_CLIENT_FAILED"
            return "FEISHU_WS_CLIENT_STOPPED"


async def _shutdown_worker(
    stop: asyncio.Event,
    worker_future: Future[None] | None,
    outbound_worker: FeishuOutboundWorker | None,
    engine: AsyncEngine,
) -> None:
    stop.set()
    if outbound_worker is not None:
        outbound_worker.wake()
    if worker_future is not None:
        try:
            await asyncio.wrap_future(worker_future)
        except asyncio.CancelledError:
            worker_future.cancel()
        except Exception:
            pass
    await engine.dispose()


def build_feishu_worker_runtime(
    settings: FeishuWorkerSettings,
    *,
    bindings: LarkSdkBindings | None = None,
    bridge: AsyncioThreadBridge | None = None,
) -> FeishuWorkerRuntime:
    """Build clients only after both APP_ENV and FEISHU_WORKER_ENABLED pass."""

    if not settings.enabled:
        return FeishuWorkerRuntime(enabled=False)
    app_id, app_secret = settings.require_enabled()
    resolved_bindings = bindings or load_lark_sdk_bindings()
    resolved_bridge = bridge or AsyncioThreadBridge()
    if settings.persistence_backend == "mysql_runtime":
        assert settings.mysql_runtime_url is not None
        engine = create_mysql_runtime_engine(
            settings.mysql_runtime_url,
            company_test_approved=settings.mysql_company_test_approved,
        )
        inbound_uow_factory = cast(
            FeishuInboundUnitOfWorkFactory,
            create_mysql_runtime_formal_uow_factory(engine),
        )
        outbound_uow_factory = create_mysql_runtime_feishu_outbound_uow_factory(engine)
    else:
        assert settings.database is not None
        engine = create_database_engine(settings.database)
        session_factory = create_session_factory(engine)
        inbound_uow_factory = cast(
            FeishuInboundUnitOfWorkFactory,
            lambda: SqlAlchemyUnitOfWork(session_factory),
        )
        outbound_uow_factory = cast(
            FeishuOutboundUnitOfWorkFactory,
            lambda: SqlAlchemyUnitOfWork(session_factory),
        )
    outbound_worker: FeishuOutboundWorker | None = None
    if settings.outbound_enabled:
        rest_client = build_lark_rest_client(
            resolved_bindings,
            app_id=app_id,
            app_secret=app_secret.reveal(),
        )
        card_client = OfficialFeishuCardClient(
            rest_client,
            resolved_bindings,
            app_id=app_id,
        )
        projector = FeishuCardProjector(outbound_uow_factory)
        dispatcher = FeishuCardDispatcher(
            outbound_uow_factory,
            card_client,
            enabled=True,
            worker_id=settings.worker_id,
        )
        outbound_worker = FeishuOutboundWorker(
            outbound_uow_factory,
            projector,
            dispatcher,
            enabled=True,
            batch_size=settings.batch_size,
            poll_interval_seconds=settings.poll_interval_seconds,
        )

    async def wake_after_command() -> None:
        if outbound_worker is not None:
            outbound_worker.wake()

    ingress = FeishuInboundService(
        inbound_uow_factory,
        after_command_submission=wake_after_command,
    )
    callback = OfficialFeishuMessageCallback(
        ingress,
        lark_module=resolved_bindings.lark,
        bridge=resolved_bridge,
    )
    event_handler = build_lark_event_handler(resolved_bindings, callback)
    lifecycle = build_lark_ws_client(
        resolved_bindings,
        app_id=app_id,
        app_secret=app_secret.reveal(),
        event_handler=event_handler,
    )
    return FeishuWorkerRuntime(
        enabled=True,
        bridge=resolved_bridge,
        lifecycle=lifecycle,
        outbound_worker=outbound_worker,
        engine=engine,
    )

"""Official lark-oapi 1.7.1 boundaries with injectable zero-network test doubles."""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import threading
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol, TypeVar, cast
from uuid import UUID

from pydantic import ValidationError

from contracts.feishu import (
    FEISHU_CARD_MAX_BYTES,
    FeishuCardOutcome,
    FeishuCardProjection,
    FeishuCardStage,
)
from imaging_domain.feishu_outbound import FeishuCardClient, FeishuCardDeliveryError
from imaging_domain.feishu_outbound_persistence import FeishuCardSendReceipt
from provider_adapters.feishu_fake import FakeFeishuSdkEventAdapter, FeishuSdkCallbackTarget

FEISHU_SDK_VERSION = "1.7.1"
FEISHU_CALLBACK_BUDGET_SECONDS = 3.0
FEISHU_CARD_UPDATE_WINDOW = timedelta(days=14)
_T = TypeVar("_T")


class FeishuSdkRuntimeError(RuntimeError):
    """Fixed runtime error safe for SDK logs."""


class FeishuSdkCallbackRetry(FeishuSdkRuntimeError):
    """Raise a fixed exception so the SDK reports failure and Feishu retries."""

    def __init__(self) -> None:
        super().__init__("FEISHU_CALLBACK_RETRY")


class FeishuBlockingLifecycle(Protocol):
    def start(self) -> None: ...


@dataclass(frozen=True, slots=True)
class LarkSdkBindings:
    lark: Any
    reply_request: Any
    reply_body: Any
    patch_request: Any
    patch_body: Any


def load_lark_sdk_bindings() -> LarkSdkBindings:
    """Import the pinned SDK only from the explicit worker startup path."""

    try:
        lark = importlib.import_module("lark_oapi")
        im_v1 = importlib.import_module("lark_oapi.api.im.v1")
        return LarkSdkBindings(
            lark=lark,
            reply_request=im_v1.ReplyMessageRequest,
            reply_body=im_v1.ReplyMessageRequestBody,
            patch_request=im_v1.PatchMessageRequest,
            patch_body=im_v1.PatchMessageRequestBody,
        )
    except (AttributeError, ImportError) as exc:
        raise FeishuSdkRuntimeError("FEISHU_SDK_UNAVAILABLE") from exc


class AsyncioThreadBridge:
    """Own one asyncio loop outside the SDK websocket event loop."""

    def __init__(self, *, thread_name: str = "feishu-async-bridge") -> None:
        self._thread_name = thread_name
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            raise FeishuSdkRuntimeError("FEISHU_ASYNC_BRIDGE_ALREADY_STARTED")
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name=self._thread_name,
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=2.0):
            raise FeishuSdkRuntimeError("FEISHU_ASYNC_BRIDGE_START_FAILED")

    def call(self, coroutine: Coroutine[Any, Any, _T], *, timeout: float) -> _T:
        loop = self._require_loop()
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            future.cancel()
            raise TimeoutError from None

    def submit(self, coroutine: Coroutine[Any, Any, _T]) -> Future[_T]:
        return asyncio.run_coroutine_threadsafe(coroutine, self._require_loop())

    def close(self) -> None:
        loop = self._loop
        thread = self._thread
        if loop is None or thread is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2.0)
        self._thread = None
        self._loop = None

    def _require_loop(self) -> asyncio.AbstractEventLoop:
        if not self.running or self._loop is None:
            raise FeishuSdkRuntimeError("FEISHU_ASYNC_BRIDGE_NOT_STARTED")
        return self._loop

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()


class OfficialFeishuMessageCallback:
    """Synchronous SDK callback bridged to the async PostgreSQL ingress service."""

    def __init__(
        self,
        target: FeishuSdkCallbackTarget,
        *,
        lark_module: Any,
        bridge: AsyncioThreadBridge,
        callback_budget_seconds: float = FEISHU_CALLBACK_BUDGET_SECONDS,
    ) -> None:
        if not 0 < callback_budget_seconds <= FEISHU_CALLBACK_BUDGET_SECONDS:
            raise ValueError("callback budget must be within (0, 3] seconds")
        self._bridge = bridge
        self._callback_budget_seconds = callback_budget_seconds
        self._adapter = FakeFeishuSdkEventAdapter(
            target,
            callback_budget_seconds=callback_budget_seconds,
            sdk_marshaller=official_lark_marshaller(lark_module),
        )

    def __call__(self, event: object) -> None:
        try:
            ack = self._bridge.call(
                self._adapter.handle(event),
                timeout=self._callback_budget_seconds,
            )
        except Exception as exc:
            # The SDK must receive the stable retry signal, but operators still
            # need a payload-free discriminator for callback-budget and durable
            # persistence failures.  Do not log the exception text: SDK and
            # database exceptions may carry event or connection details.
            logging.getLogger(__name__).error(
                "FEISHU_CALLBACK_EXCEPTION type=%s", type(exc).__name__
            )
            raise FeishuSdkCallbackRetry from None
        if ack.status == "retry":
            raise FeishuSdkCallbackRetry


def official_lark_marshaller(
    lark_module: Any,
) -> Callable[[object], Mapping[str, object]]:
    """Return the documented ``lark.JSON.marshal`` strict mapping boundary."""

    def marshal(data: object) -> Mapping[str, object]:
        serialized = lark_module.JSON.marshal(data)
        decoded = json.loads(serialized)
        if not isinstance(decoded, dict) or any(not isinstance(key, str) for key in decoded):
            raise FeishuSdkRuntimeError("FEISHU_SDK_MARSHAL_INVALID")
        return cast(Mapping[str, object], decoded)

    return marshal


def build_lark_event_handler(bindings: LarkSdkBindings, callback: object) -> object:
    """Register only p2 im.message.receive_v1; no v1/custom/card handlers."""

    try:
        return (
            bindings.lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(callback)
            .build()
        )
    except Exception:
        raise FeishuSdkRuntimeError("FEISHU_EVENT_HANDLER_BUILD_FAILED") from None


def build_lark_ws_client(
    bindings: LarkSdkBindings,
    *,
    app_id: str,
    app_secret: str,
    event_handler: object,
) -> FeishuBlockingLifecycle:
    """Construct exactly one auto-reconnecting client with raw logs suppressed."""

    try:
        client = bindings.lark.ws.Client(
            app_id,
            app_secret,
            event_handler=event_handler,
            log_level=bindings.lark.LogLevel.ERROR,
            auto_reconnect=True,
        )
    except Exception:
        raise FeishuSdkRuntimeError("FEISHU_WS_CLIENT_BUILD_FAILED") from None
    return cast(FeishuBlockingLifecycle, client)


def build_lark_rest_client(
    bindings: LarkSdkBindings,
    *,
    app_id: str,
    app_secret: str,
) -> object:
    try:
        return (
            bindings.lark.Client.builder()
            .app_id(app_id)
            .app_secret(app_secret)
            .log_level(bindings.lark.LogLevel.ERROR)
            .build()
        )
    except Exception:
        raise FeishuSdkRuntimeError("FEISHU_REST_CLIENT_BUILD_FAILED") from None


def render_feishu_interactive_card(projection: FeishuCardProjection) -> str:
    """Render a deterministic shared card and validate the final wire JSON size."""

    raw_projection = projection.model_dump(mode="json", by_alias=True)
    try:
        projection = FeishuCardProjection.model_validate(raw_projection)
    except ValidationError:
        encoded_projection = json.dumps(
            raw_projection,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        code = (
            "FEISHU_CARD_TOO_LARGE"
            if len(encoded_projection) > FEISHU_CARD_MAX_BYTES
            else "FEISHU_CARD_INVALID"
        )
        raise FeishuCardDeliveryError(code) from None
    elements: list[dict[str, object]] = [
        {
            "tag": "markdown",
            "content": projection.public_markdown,
            "element_id": "public_answer",
        }
    ]
    if projection.citation_ids:
        elements.append(
            {
                "tag": "markdown",
                "content": "**引用 ID**\n"
                + "\n".join(f"- `{value}`" for value in projection.citation_ids),
                "element_id": "citations",
            }
        )
    if projection.result_basis:
        elements.append(
            {
                "tag": "markdown",
                "content": "**结果依据**\n"
                + "\n".join(f"- {value}" for value in projection.result_basis),
                "element_id": "result_basis",
            }
        )
    if projection.limitations:
        elements.append(
            {
                "tag": "markdown",
                "content": "**边界说明**\n"
                + "\n".join(f"- {value}" for value in projection.limitations),
                "element_id": "limitations",
            }
        )
    technical_parts = [
        *(f"ResultRef {value}" for value in projection.result_refs),
        f"Trace {projection.trace_id}",
        f"Request {projection.request_id}",
    ]
    elements.append(
        {
            "tag": "div",
            "text": {
                "tag": "plain_text",
                "content": "技术追踪信息（审计/排障） · " + " · ".join(technical_parts),
                "text_size": "notation",
                "text_color": "grey",
            },
            "element_id": "technical_tracking",
        }
    )
    card = {
        "schema": "2.0",
        "config": {"update_multi": True},
        "header": {
            "title": {"tag": "plain_text", "content": projection.title},
            "template": _header_template(projection),
        },
        "body": {"elements": elements},
    }
    encoded = json.dumps(
        card,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    if len(encoded.encode("utf-8")) > FEISHU_CARD_MAX_BYTES:
        raise FeishuCardDeliveryError("FEISHU_CARD_TOO_LARGE")
    return encoded


class OfficialFeishuCardClient(FeishuCardClient):
    """Async domain adapter over the SDK's synchronous reply/patch methods."""

    def __init__(
        self,
        rest_client: object,
        bindings: LarkSdkBindings,
        *,
        app_id: str,
    ) -> None:
        self._rest_client = rest_client
        self._bindings = bindings
        self._app_id = app_id

    async def reply_with_initial_card(
        self,
        *,
        app_id: str,
        source_message_id: str,
        reply_idempotency_key: UUID,
        card_idempotency_key: UUID,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardSendReceipt:
        del reply_idempotency_key, now
        self._require_app(app_id)
        card_json = render_feishu_interactive_card(projection)
        try:
            return await asyncio.to_thread(
                self._reply_sync,
                source_message_id,
                card_idempotency_key,
                card_json,
            )
        except FeishuCardDeliveryError:
            raise
        except TimeoutError:
            raise FeishuCardDeliveryError("FEISHU_TIMEOUT") from None
        except Exception:
            raise FeishuCardDeliveryError("FEISHU_SERVER_ERROR") from None

    async def update_card(
        self,
        *,
        app_id: str,
        card_message_id: str,
        update_idempotency_key: UUID,
        projection: FeishuCardProjection,
        initial_sent_at: datetime,
        now: datetime,
    ) -> FeishuCardSendReceipt:
        del update_idempotency_key
        self._require_app(app_id)
        if now - initial_sent_at > FEISHU_CARD_UPDATE_WINDOW:
            raise FeishuCardDeliveryError("FEISHU_UPDATE_WINDOW_EXPIRED")
        card_json = render_feishu_interactive_card(projection)
        try:
            return await asyncio.to_thread(self._patch_sync, card_message_id, card_json)
        except FeishuCardDeliveryError:
            raise
        except TimeoutError:
            raise FeishuCardDeliveryError("FEISHU_TIMEOUT") from None
        except Exception:
            raise FeishuCardDeliveryError("FEISHU_SERVER_ERROR") from None

    def _reply_sync(
        self,
        source_message_id: str,
        idempotency_key: UUID,
        card_json: str,
    ) -> FeishuCardSendReceipt:
        body = (
            self._bindings.reply_body.builder()
            .content(card_json)
            .msg_type("interactive")
            .reply_in_thread(False)
            .uuid(str(idempotency_key))
            .build()
        )
        request = (
            self._bindings.reply_request.builder()
            .message_id(source_message_id)
            .request_body(body)
            .build()
        )
        response = self._rest_client.im.v1.message.reply(request)  # type: ignore[attr-defined]
        message_id = _response_message_id(response)
        return FeishuCardSendReceipt(
            reply_message_id=message_id,
            card_message_id=message_id,
        )

    def _patch_sync(self, card_message_id: str, card_json: str) -> FeishuCardSendReceipt:
        body = self._bindings.patch_body.builder().content(card_json).build()
        request = (
            self._bindings.patch_request.builder()
            .message_id(card_message_id)
            .request_body(body)
            .build()
        )
        response = self._rest_client.im.v1.message.patch(request)  # type: ignore[attr-defined]
        _require_response_success(response)
        return FeishuCardSendReceipt(reply_message_id=None, card_message_id=card_message_id)

    def _require_app(self, app_id: str) -> None:
        if app_id != self._app_id:
            raise FeishuCardDeliveryError("FEISHU_APP_MISMATCH")


def _response_message_id(response: object) -> str:
    _require_response_success(response)
    data = getattr(response, "data", None)
    message_id = getattr(data, "message_id", None)
    if not isinstance(message_id, str) or not message_id:
        raise FeishuCardDeliveryError("FEISHU_RESPONSE_INVALID")
    return message_id


def _require_response_success(response: object) -> None:
    success = getattr(response, "success", None)
    if not callable(success) or not success():
        raise _mapped_response_error(response)


def _mapped_response_error(response: object) -> FeishuCardDeliveryError:
    code = getattr(response, "code", None)
    retry_after = getattr(response, "retry_after", None)
    retry_seconds = (
        float(retry_after)
        if isinstance(retry_after, (int, float)) and 0 <= retry_after <= 3600
        else None
    )
    if code in {408, 504}:
        return FeishuCardDeliveryError("FEISHU_TIMEOUT")
    if code in {429, 230020, 99991400}:
        return FeishuCardDeliveryError(
            "FEISHU_RATE_LIMITED",
            retry_after_seconds=retry_seconds,
        )
    if code in {500, 502, 503, 99991601, 99991602}:
        return FeishuCardDeliveryError("FEISHU_SERVER_ERROR")
    if code in {401, 403, 230027, 99991663, 99991664}:
        return FeishuCardDeliveryError("FEISHU_PERMISSION_DENIED")
    if code in {404, 230011, 230031, 230042}:
        return FeishuCardDeliveryError("FEISHU_MESSAGE_NOT_UPDATABLE")
    return FeishuCardDeliveryError("FEISHU_CLIENT_ERROR")


def _header_template(projection: FeishuCardProjection) -> str:
    if projection.stage is FeishuCardStage.FINAL:
        return {
            FeishuCardOutcome.SUCCEEDED: "green",
            FeishuCardOutcome.FAILED: "red",
            FeishuCardOutcome.INSUFFICIENT: "orange",
            FeishuCardOutcome.IN_PROGRESS: "orange",
        }[projection.outcome]
    return {
        FeishuCardStage.QUEUED: "grey",
        FeishuCardStage.UNDERSTANDING: "blue",
        FeishuCardStage.RETRIEVING: "wathet",
        FeishuCardStage.VALIDATING: "turquoise",
        FeishuCardStage.COMPOSING: "indigo",
    }[projection.stage]

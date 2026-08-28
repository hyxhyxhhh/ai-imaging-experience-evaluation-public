"""Zero-network proofs for the official Feishu reply/patch adapter boundary."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import ClassVar
from uuid import uuid4

import pytest

from contracts.feishu import (
    FEISHU_CARD_MAX_BYTES,
    FeishuCardOutcome,
    FeishuCardProjection,
    FeishuCardStage,
)
from imaging_domain.feishu_outbound import FeishuCardDeliveryError
from provider_adapters.feishu_sdk import (
    LarkSdkBindings,
    OfficialFeishuCardClient,
    build_lark_rest_client,
    render_feishu_interactive_card,
)


class _ModelBuilder:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def __getattr__(self, name: str) -> object:
        def set_value(value: object) -> _ModelBuilder:
            self.values[name] = value
            return self

        return set_value

    def build(self) -> SimpleNamespace:
        return SimpleNamespace(**self.values)


class _SdkModel:
    @classmethod
    def builder(cls) -> _ModelBuilder:
        return _ModelBuilder()


class _Response:
    def __init__(
        self,
        *,
        message_id: str = "om_card_synthetic",
        code: int = 0,
        retry_after: float | None = None,
        include_data: bool = True,
    ) -> None:
        self.code = code
        self.retry_after = retry_after
        self.data = SimpleNamespace(message_id=message_id) if include_data else None

    def success(self) -> bool:
        return self.code == 0


class _MessageApi:
    def __init__(self) -> None:
        self.reply_requests: list[SimpleNamespace] = []
        self.patch_requests: list[SimpleNamespace] = []
        self.thread_ids: list[int] = []
        self.reply_response = _Response()
        self.patch_response = _Response(include_data=False)
        self.reply_error: Exception | None = None

    def reply(self, request: SimpleNamespace) -> _Response:
        self.reply_requests.append(request)
        self.thread_ids.append(threading.get_ident())
        if self.reply_error is not None:
            raise self.reply_error
        return self.reply_response

    def patch(self, request: SimpleNamespace) -> _Response:
        self.patch_requests.append(request)
        self.thread_ids.append(threading.get_ident())
        return self.patch_response


def _bindings() -> LarkSdkBindings:
    return LarkSdkBindings(
        lark=SimpleNamespace(),
        reply_request=_SdkModel,
        reply_body=_SdkModel,
        patch_request=_SdkModel,
        patch_body=_SdkModel,
    )


def _projection() -> FeishuCardProjection:
    return FeishuCardProjection(
        stage=FeishuCardStage.FINAL,
        outcome=FeishuCardOutcome.SUCCEEDED,
        title="公开结果",
        public_markdown="这是来自正式公开事实的答案。",
        trace_id="trace-synthetic",
        request_id="request-synthetic",
        citation_ids=["citation-approved"],
        result_basis=["CN5C · AG23 基础档位 · 2 个有效轮次"],
        result_refs=["result-approved"],
        limitations=["信息不足时不推测。"],
    )


def _client(api: _MessageApi) -> OfficialFeishuCardClient:
    rest_client = SimpleNamespace(
        im=SimpleNamespace(v1=SimpleNamespace(message=api))
    )
    return OfficialFeishuCardClient(
        rest_client,
        _bindings(),
        app_id="cli_synthetic",
    )


def test_renderer_is_deterministic_shared_card_v2_and_final_wire_size_is_bounded() -> None:
    first = render_feishu_interactive_card(_projection())
    second = render_feishu_interactive_card(_projection())
    assert first == second
    assert len(first.encode("utf-8")) <= FEISHU_CARD_MAX_BYTES
    card = json.loads(first)
    assert card["schema"] == "2.0"
    assert card["config"] == {"update_multi": True}
    assert card["header"]["title"]["content"] == "公开结果"
    assert card["header"]["template"] == "green"
    rendered = json.dumps(card, ensure_ascii=False)
    assert '"tag": "note"' not in rendered
    assert "citation-approved" in rendered
    assert "CN5C · AG23 基础档位 · 2 个有效轮次" in rendered
    assert "信息不足时不推测" in rendered
    basis = next(
        item for item in card["body"]["elements"] if item["element_id"] == "result_basis"
    )
    tracking = next(
        item
        for item in card["body"]["elements"]
        if item["element_id"] == "technical_tracking"
    )
    element_ids = [element["element_id"] for element in card["body"]["elements"]]
    assert len(element_ids) == len(set(element_ids))
    assert len(tracking["element_id"]) <= 20
    assert tracking["element_id"].replace("_", "").isalnum()
    assert all(
        element.get("tag") != "note" for element in card["body"]["elements"]
    )
    assert tracking == {
        "tag": "div",
        "element_id": "technical_tracking",
        "text": {
            "tag": "plain_text",
            "content": (
                "技术追踪信息（审计/排障） · ResultRef result-approved · "
                "Trace trace-synthetic · Request request-synthetic"
            ),
            "text_size": "notation",
            "text_color": "grey",
        },
    }
    assert "result-approved" not in basis["content"]
    assert "result-approved" in tracking["text"]["content"]
    assert "trace-synthetic" in tracking["text"]["content"]
    assert "request-synthetic" in tracking["text"]["content"]
    assert all(item["element_id"] != "result_refs" for item in card["body"]["elements"])
    for forbidden in ("prompt", "chain_of_thought", "provider_raw", "app_secret"):
        assert forbidden not in rendered.casefold()


@pytest.mark.parametrize(
    ("outcome", "expected_template"),
    [
        (FeishuCardOutcome.INSUFFICIENT, "orange"),
        (FeishuCardOutcome.FAILED, "red"),
    ],
)
def test_no_result_and_failed_final_cards_never_render_as_success_green(
    outcome: FeishuCardOutcome,
    expected_template: str,
) -> None:
    projection = _projection().model_copy(
        update={"outcome": outcome, "result_basis": [], "result_refs": []}
    )
    card = json.loads(render_feishu_interactive_card(projection))
    assert card["header"]["template"] == expected_template
    assert card["header"]["template"] != "green"
    rendered = json.dumps(card, ensure_ascii=False)
    assert "结果依据" not in rendered
    assert "CN5C" not in rendered


@pytest.mark.asyncio
async def test_initial_reply_and_patch_use_official_fields_stable_uuid_and_to_thread() -> None:
    api = _MessageApi()
    client = _client(api)
    card_key = uuid4()
    caller_thread = threading.get_ident()
    now = datetime(2026, 8, 11, tzinfo=UTC)
    receipt = await client.reply_with_initial_card(
        app_id="cli_synthetic",
        source_message_id="om_source_synthetic",
        reply_idempotency_key=uuid4(),
        card_idempotency_key=card_key,
        projection=_projection(),
        now=now,
    )
    assert receipt.reply_message_id == "om_card_synthetic"
    assert receipt.card_message_id == "om_card_synthetic"
    reply = api.reply_requests[0]
    assert reply.message_id == "om_source_synthetic"
    assert reply.request_body.msg_type == "interactive"
    assert reply.request_body.reply_in_thread is False
    assert reply.request_body.uuid == str(card_key)
    assert json.loads(reply.request_body.content)["config"]["update_multi"] is True

    await client.update_card(
        app_id="cli_synthetic",
        card_message_id=receipt.card_message_id,
        update_idempotency_key=uuid4(),
        projection=_projection(),
        initial_sent_at=now,
        now=now + timedelta(minutes=1),
    )
    patch = api.patch_requests[0]
    assert patch.message_id == "om_card_synthetic"
    assert json.loads(patch.request_body.content)["schema"] == "2.0"
    assert all(thread_id != caller_thread for thread_id in api.thread_ids)

    await client.reply_with_initial_card(
        app_id="cli_synthetic",
        source_message_id="om_source_synthetic",
        reply_idempotency_key=uuid4(),
        card_idempotency_key=card_key,
        projection=_projection(),
        now=now,
    )
    assert [request.request_body.uuid for request in api.reply_requests] == [
        str(card_key),
        str(card_key),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "expected", "retryable"),
    [
        (429, "FEISHU_RATE_LIMITED", True),
        (503, "FEISHU_SERVER_ERROR", True),
        (403, "FEISHU_PERMISSION_DENIED", False),
        (404, "FEISHU_MESSAGE_NOT_UPDATABLE", False),
        (400, "FEISHU_CLIENT_ERROR", False),
    ],
)
async def test_response_errors_map_to_sanitized_delivery_codes(
    code: int,
    expected: str,
    retryable: bool,
) -> None:
    api = _MessageApi()
    api.reply_response = _Response(code=code, retry_after=2.5)
    with pytest.raises(FeishuCardDeliveryError) as caught:
        await _client(api).reply_with_initial_card(
            app_id="cli_synthetic",
            source_message_id="om_source_synthetic",
            reply_idempotency_key=uuid4(),
            card_idempotency_key=uuid4(),
            projection=_projection(),
            now=datetime(2026, 8, 11, tzinfo=UTC),
        )
    assert caught.value.code == expected
    assert caught.value.retryable is retryable
    assert str(caught.value) == expected
    if code == 429:
        assert caught.value.retry_after_seconds == 2.5


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError("synthetic raw timeout"), "FEISHU_TIMEOUT"),
        (RuntimeError("synthetic raw response"), "FEISHU_SERVER_ERROR"),
    ],
)
async def test_transport_exceptions_map_without_exposing_raw_details(
    error: Exception,
    expected: str,
) -> None:
    api = _MessageApi()
    api.reply_error = error
    with pytest.raises(FeishuCardDeliveryError) as caught:
        await _client(api).reply_with_initial_card(
            app_id="cli_synthetic",
            source_message_id="om_source_synthetic",
            reply_idempotency_key=uuid4(),
            card_idempotency_key=uuid4(),
            projection=_projection(),
            now=datetime(2026, 8, 11, tzinfo=UTC),
        )
    assert str(caught.value) == expected
    assert "synthetic raw" not in repr(caught.value) + str(caught.value)


@pytest.mark.asyncio
async def test_final_wire_oversize_sensitive_projection_and_update_window_fail_closed() -> None:
    oversized = FeishuCardProjection.model_construct(
        stage=FeishuCardStage.FINAL,
        title="Synthetic",
        public_markdown="测" * 8_000,
        trace_id="trace-synthetic",
        request_id="request-synthetic",
        citation_ids=[],
        result_refs=[],
        limitations=["边" * 500 for _ in range(20)],
    )
    with pytest.raises(FeishuCardDeliveryError, match="FEISHU_CARD_TOO_LARGE"):
        render_feishu_interactive_card(oversized)

    sensitive = FeishuCardProjection.model_construct(
        stage=FeishuCardStage.FINAL,
        title="Synthetic",
        public_markdown="<thinking>private</thinking>",
        trace_id="trace-synthetic",
        request_id="request-synthetic",
        citation_ids=[],
        result_refs=[],
        limitations=[],
    )
    with pytest.raises(FeishuCardDeliveryError, match="FEISHU_CARD_INVALID"):
        render_feishu_interactive_card(sensitive)

    now = datetime(2026, 8, 11, tzinfo=UTC)
    with pytest.raises(FeishuCardDeliveryError, match="FEISHU_UPDATE_WINDOW_EXPIRED"):
        await _client(_MessageApi()).update_card(
            app_id="cli_synthetic",
            card_message_id="om_card_synthetic",
            update_idempotency_key=uuid4(),
            projection=_projection(),
            initial_sent_at=now,
            now=now + timedelta(days=14, microseconds=1),
        )


class _RestBuilder:
    built: ClassVar[list[_RestBuilder]] = []

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def app_id(self, value: str) -> _RestBuilder:
        self.values["app_id"] = value
        return self

    def app_secret(self, value: str) -> _RestBuilder:
        self.values["app_secret"] = value
        return self

    def log_level(self, value: str) -> _RestBuilder:
        self.values["log_level"] = value
        return self

    def build(self) -> SimpleNamespace:
        self.built.append(self)
        return SimpleNamespace()


class _RestFactory:
    @classmethod
    def builder(cls) -> _RestBuilder:
        return _RestBuilder()


def test_rest_client_rejects_info_and_debug_logging() -> None:
    _RestBuilder.built.clear()
    bindings = LarkSdkBindings(
        lark=SimpleNamespace(
            Client=_RestFactory,
            LogLevel=SimpleNamespace(ERROR="ERROR", INFO="RAW_INFO", DEBUG="RAW_DEBUG"),
        ),
        reply_request=_SdkModel,
        reply_body=_SdkModel,
        patch_request=_SdkModel,
        patch_body=_SdkModel,
    )
    build_lark_rest_client(
        bindings,
        app_id="cli_synthetic",
        app_secret="synthetic-secret-never-real",
    )
    assert _RestBuilder.built[0].values["log_level"] == "ERROR"
    assert _RestBuilder.built[0].values["log_level"] not in {"RAW_INFO", "RAW_DEBUG"}

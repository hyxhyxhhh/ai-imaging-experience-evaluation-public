from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.fixture
async def engine():
    e = create_async_engine(os.environ["MYSQL_POC_RUNTIME_URL"])
    try:
        yield e
    finally:
        await e.dispose()


async def call(c, p, *v):
    await c.execute(
        text(f"CALL {p}({','.join(':v' + str(i) for i in range(len(v)))})"),
        {f"v{i}": x for i, x in enumerate(v)},
    )


async def test_feishu_delivery_state_idempotency_and_fencing(engine):
    tenant, ingress, delivery, command, conversation = [uuid4() for _ in range(5)]
    reply, card = uuid4(), uuid4()
    event_id, message_id = f"event-{uuid4()}", f"message-{uuid4()}"
    fingerprint = uuid4().hex + "0" * 32
    async with engine.begin() as c:
        await call(
            c,
            "imaging_ai_phase3_feishu_register",
            ingress.bytes,
            tenant.bytes,
            event_id,
            message_id,
            fingerprint,
        )
        await call(
            c,
            "imaging_ai_phase3_feishu_register",
            uuid4().bytes,
            tenant.bytes,
            event_id,
            message_id,
            fingerprint,
        )
        assert (
            await c.scalar(
                text("SELECT COUNT(*) FROM imaging_ai_phase3_feishu_ingress WHERE event_id=:event"),
                {"event": event_id},
            )
            == 1
        )
        await call(
            c,
            "imaging_ai_phase3_feishu_create_delivery",
            delivery.bytes,
            tenant.bytes,
            ingress.bytes,
            command.bytes,
            conversation.bytes,
            reply.bytes,
            card.bytes,
            "{}",
        )
        await call(c, "imaging_ai_phase3_feishu_advance", delivery.bytes, "composing", 4, "{}")
        with pytest.raises(OperationalError):
            await call(c, "imaging_ai_phase3_feishu_advance", delivery.bytes, "retrieving", 2, "{}")
    async with engine.begin() as c:
        await call(c, "imaging_ai_phase3_feishu_claim", delivery.bytes, "new", 20)
        token = await c.scalar(
            text("SELECT fencing_token FROM imaging_ai_phase3_feishu_deliveries WHERE id=:i"),
            {"i": delivery.bytes},
        )
        with pytest.raises(OperationalError):
            await call(
                c,
                "imaging_ai_phase3_feishu_succeed",
                delivery.bytes,
                "old",
                token - 1,
                "reply",
                "card",
            )
        await call(
            c, "imaging_ai_phase3_feishu_succeed", delivery.bytes, "new", token, "reply", "card"
        )
        with pytest.raises(OperationalError):
            await c.execute(
                text('UPDATE imaging_ai_phase3_feishu_deliveries SET card_message_id="tamper"')
            )


async def test_feishu_delivery_rollback_and_duplicate_delivery(engine):
    tenant, ingress, _delivery, _command, _conversation = [uuid4() for _ in range(5)]
    async with engine.connect() as c:
        tx = await c.begin()
        await call(
            c,
            "imaging_ai_phase3_feishu_register",
            ingress.bytes,
            tenant.bytes,
            "event2",
            "message2",
            "b" * 64,
        )
        await tx.rollback()
    async with engine.connect() as c:
        assert (
            await c.scalar(
                text(
                    'SELECT COUNT(*) FROM imaging_ai_phase3_feishu_ingress WHERE event_id="event2"'
                )
            )
            == 0
        )

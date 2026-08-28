"""PostgreSQL vertical proof for the TASK-011D formal advisor boundary."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.formal_app import create_formal_app
from apps.api.formal_config import FormalApiSettings
from contracts.intelligent_answering import (
    DEFAULT_SYNTHETIC_DATASET_ID,
    AdvisorAnswerMode,
    AdvisorDraft,
    AdvisorySourceType,
    ConfidenceLevel,
    IntelligentAdvisorTurn,
    IntelligentAnswerQuery,
    ProjectionChannel,
    RetrievalStatus,
)
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp
from database.config import DatabaseSettings
from database.models import DifyOrchestrationTurnRow
from database.session import create_session_factory
from imaging_domain.intelligent_advisor_formal import IntelligentAdvisorFormalGateway
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    EvidenceCandidate,
    FakeExternalSearchGateway,
    FakeKnowledgeGateway,
    GatewayResult,
    InMemoryAdvisoryTurnStore,
    IntelligentAnswerCoordinator,
    project_advisor_turn,
)
from provider_adapters.intelligent_answering import (
    DifyAdvisorDraftClient,
    DifyAdvisorResponseMode,
)

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]

TOKEN = "synthetic-advisor-formal-token-000000000000"
PROVIDER_CONVERSATION_ID = "synthetic-provider-conversation-private"
PROVIDER_MESSAGE_ID = "synthetic-provider-message-private"
PROVIDER_TASK_ID = "synthetic-provider-task-private"
NOW = datetime(2026, 8, 14, tzinfo=UTC)


def _settings() -> FormalApiSettings:
    return FormalApiSettings(
        profile="local_mvp",
        bind_host="127.0.0.1",
        auth_token=TOKEN,
        database=DatabaseSettings(
            url="postgresql+psycopg://unused@127.0.0.1/imaging_business_test",
            ssl_mode="disable",
        ),
        dispatcher_enabled=False,
        gateway_timeout_seconds=2.0,
        dispatcher_poll_interval_seconds=0.01,
    )


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def _candidate(source: AdvisorySourceType) -> EvidenceCandidate:
    suffix = source.value.replace("_", "-")
    locator = {
        AdvisorySourceType.CONFIRMED_RESULT: "result:synthetic-confirmed",
        AdvisorySourceType.APPROVED_KNOWLEDGE: "segment:synthetic-approved",
        AdvisorySourceType.PUBLIC_WEB: "https://example.com/synthetic-public-source",
    }[source]
    is_knowledge = source is AdvisorySourceType.APPROVED_KNOWLEDGE
    return EvidenceCandidate(
        source_type=source,
        source_ref=f"candidate:{source.value}:formal-api",
        title=f"Synthetic {source.value} evidence",
        summary=f"Bounded synthetic summary for {source.value}.",
        locator_value=locator,
        retrieved_at=NOW,
        provider_dataset_id=DEFAULT_SYNTHETIC_DATASET_ID if is_knowledge else None,
        provider_document_id=f"document-{suffix}" if is_knowledge else None,
        provider_segment_id=f"segment-{suffix}" if is_knowledge else None,
    )


def _result(source: AdvisorySourceType) -> GatewayResult:
    return GatewayResult(
        status=RetrievalStatus.SUCCEEDED,
        candidates=(_candidate(source),),
        total_count=1,
        snapshot_version=f"snapshot:{source.value}:formal-api",
    )


class _ConfirmedGateway:
    def __init__(self) -> None:
        self.calls = 0
        self.queries: list[IntelligentAnswerQuery] = []
        self.contexts: list[AdvisorySecurityContext] = []

    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        assert collection_ref is None
        assert cursor is None
        self.calls += 1
        self.queries.append(query)
        self.contexts.append(context)
        return _result(AdvisorySourceType.CONFIRMED_RESULT)


class _CapturingTurnStore(InMemoryAdvisoryTurnStore):
    def __init__(self) -> None:
        super().__init__()
        self.latest: IntelligentAdvisorTurn | None = None

    async def put(
        self,
        turn_ref: str,
        request_sha256: str,
        turn: IntelligentAdvisorTurn,
    ) -> IntelligentAdvisorTurn:
        stored = await super().put(turn_ref, request_sha256, turn)
        self.latest = stored
        return stored


def _blocking_provider_response(evidence_ids: list[str]) -> httpx.Response:
    draft = AdvisorDraft(
        answer_mode=AdvisorAnswerMode.PROFESSIONAL_DIRECT,
        main_answer="Synthetic formal advisor answer.",
        judgement_summary="Three synthetic sources support the answer.",
        confidence=ConfidenceLevel.HIGH,
        confidence_note="All mandatory synthetic source slots completed.",
        cited_evidence_refs=evidence_ids,
        conflicts=[],
        next_steps=["Validate the synthetic conclusion."],
    )
    return httpx.Response(
        200,
        json={
            "event": "message",
            "task_id": PROVIDER_TASK_ID,
            "message_id": PROVIDER_MESSAGE_ID,
            "conversation_id": PROVIDER_CONVERSATION_ID,
            "answer": draft.model_dump_json(by_alias=True),
            "metadata": {"retriever_resources": []},
            "mode": "advanced-chat",
            "created_at": 1,
        },
    )


@pytest.mark.asyncio
async def test_formal_api_persists_exact_projection_without_public_provider_trace(
    database_engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        session_factory,
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    confirmed = _ConfirmedGateway()
    knowledge = FakeKnowledgeGateway(_result(AdvisorySourceType.APPROVED_KNOWLEDGE))
    external = FakeExternalSearchGateway(_result(AdvisorySourceType.PUBLIC_WEB))
    turn_store = _CapturingTurnStore()
    coordinator = IntelligentAnswerCoordinator(
        confirmed_results=confirmed,
        knowledge=knowledge,
        external_search=external,
        model=None,
        turn_store=turn_store,
        source_timeout_seconds=0.5,
        max_context_items=12,
        max_context_utf8_bytes=9_000,
    )
    provider_calls = 0

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal provider_calls
        provider_calls += 1
        outgoing = cast(dict[str, Any], json.loads(request.content))
        model_input = cast(
            dict[str, Any],
            json.loads(outgoing["inputs"]["advisor_model_input_json"]),
        )
        evidence_ids = [
            cast(str, item["evidenceId"])
            for item in cast(list[dict[str, Any]], model_input["evidenceItems"])
        ]
        return _blocking_provider_response(evidence_ids)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(provider_handler)
    ) as provider_client:
        gateway = IntelligentAdvisorFormalGateway(
            coordinator=coordinator,
            draft_client=DifyAdvisorDraftClient(
                endpoint="https://provider.example.test/v1/advisor",
                api_key="synthetic-provider-token-000000000000",
                response_mode=DifyAdvisorResponseMode.BLOCKING,
                client=provider_client,
            ),
            model_version="synthetic-formal-advisor-v1",
        )
        app = create_formal_app(
            settings=_settings(),
            engine=database_engine,
            gateway=gateway,
        )
        runtime = app.state.formal_runtime
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            created = await client.post(
                "/api/v1/conversations",
                headers=_auth(),
                json={"title": "Synthetic advisor vertical proof"},
            )
            assert created.status_code == 201, created.text
            conversation_id = created.json()["conversation"]["id"]
            message_path = f"/api/v1/conversations/{conversation_id}/messages"
            idempotency_key = "synthetic-advisor-formal-api-001"
            request_body = {"content": "Compare CN5C synthetic evidence"}

            accepted = await client.post(
                message_path,
                headers={**_auth(), "Idempotency-Key": idempotency_key},
                json=request_body,
            )
            assert accepted.status_code == 202, accepted.text
            accepted_body = accepted.json()
            assert await runtime.build_dispatcher(worker_id="synthetic-advisor-worker").run_once()

            status = await client.get(accepted_body["statusUrl"], headers=_auth())
            messages = await client.get(message_path, headers=_auth())
            events = await client.get(accepted_body["eventsUrl"], headers=_auth())
            replay = await client.post(
                message_path,
                headers={**_auth(), "Idempotency-Key": idempotency_key},
                json=request_body,
            )
            assert (
                await runtime.build_dispatcher(
                    worker_id="synthetic-advisor-replay-worker"
                ).run_once()
                is False
            )

    assert status.status_code == 200, status.text
    assert status.json()["status"] == "succeeded"
    assert messages.status_code == 200, messages.text
    assert events.status_code == 200, events.text
    assert replay.status_code == 202, replay.text
    assert replay.json()["idempotentReplay"] is True
    assert replay.json()["jobId"] == accepted_body["jobId"]

    message_items = messages.json()["items"]
    assistant = next(item for item in message_items if item["role"] == "assistant")
    content = assistant["content"]
    assert content["kind"] == "assistant_answer"
    assert turn_store.latest is not None
    turn = turn_store.latest
    expected_projection = project_advisor_turn(turn, ProjectionChannel.WEB).model_dump(
        mode="json", by_alias=True
    )
    assert content["advisorProjection"] == expected_projection
    assert "providerTrace" not in content

    public_payload = messages.text + events.text + status.text + replay.text
    assert "providerTrace" not in public_payload
    for provider_id in (
        PROVIDER_CONVERSATION_ID,
        PROVIDER_MESSAGE_ID,
        PROVIDER_TASK_ID,
    ):
        assert provider_id not in public_payload
    assert "event: conversation.answer.completed" in events.text

    async with session_factory() as session:
        stored_turn = await session.scalar(
            select(DifyOrchestrationTurnRow).where(
                DifyOrchestrationTurnRow.id == UUID(accepted_body["jobId"])
            )
        )
    assert stored_turn is not None
    assert stored_turn.status == "completed"
    assert stored_turn.provider_conversation_id == PROVIDER_CONVERSATION_ID
    assert stored_turn.provider_message_id == PROVIDER_MESSAGE_ID
    assert stored_turn.provider_task_id == PROVIDER_TASK_ID
    assert confirmed.calls == knowledge.calls == external.calls == provider_calls == 1

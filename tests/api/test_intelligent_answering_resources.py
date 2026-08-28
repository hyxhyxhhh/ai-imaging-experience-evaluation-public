"""Application-resource and worker gates for TASK-011D Round 2."""

from collections.abc import Mapping
from uuid import UUID

import pytest

from apps.api.intelligent_answering_resources import (
    MEMORY_SINGLE_WORKER,
    AdvisorApplicationResources,
    AdvisorResourceConfigurationError,
)
from contracts.intelligent_answering import (
    AdvisorySourceType,
    AdvisoryTurnKind,
    IntelligentAdvisorTurn,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from database.intelligent_answering_repository import (
    ConfirmedResultCollectionSnapshot,
    InMemoryConfirmedResultCollectionStore,
)
from imaging_domain.intelligent_answering import (
    AdvisorPreparation,
    AdvisorySecurityContext,
    FakeAdvisorModel,
    FakeExternalSearchGateway,
    FakeKnowledgeGateway,
    GatewayResult,
    IntelligentAnswerCoordinator,
)
from scripts.run_local_mvp import main as run_local_mvp


class _EmptyConfirmedResultGateway:
    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        del query, context, collection_ref, cursor
        return _empty_result(AdvisorySourceType.CONFIRMED_RESULT)


def _empty_result(source: AdvisorySourceType) -> GatewayResult:
    return GatewayResult(
        status=RetrievalStatus.EMPTY,
        candidates=(),
        total_count=0,
        snapshot_version=f"snapshot:{source.value}:empty",
    )


def _query(case_number: int) -> IntelligentAnswerQuery:
    return IntelligentAnswerQuery(
        turn_ref=f"turn:resource:{case_number}",
        conversation_id="44444444-4444-4444-8444-444444444444",
        user_query=f"AG23 score comparison case {case_number}",
        subjects=["CN5C"],
        turn_kind=AdvisoryTurnKind.ANALYSIS,
    )


def _security_context() -> AdvisorySecurityContext:
    return AdvisorySecurityContext(
        tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        user_id=UUID("22222222-2222-4222-8222-222222222222"),
        allowed_scope_ids=frozenset({UUID("33333333-3333-4333-8333-333333333333")}),
    )


def _coordinator(resources: AdvisorApplicationResources) -> IntelligentAnswerCoordinator:
    return IntelligentAnswerCoordinator(
        confirmed_results=_EmptyConfirmedResultGateway(),
        knowledge=FakeKnowledgeGateway(_empty_result(AdvisorySourceType.APPROVED_KNOWLEDGE)),
        external_search=FakeExternalSearchGateway(_empty_result(AdvisorySourceType.PUBLIC_WEB)),
        model=None,
        turn_store=resources.turn_store,
        preparation_store=resources.preparation_store,
    )


def test_application_resources_share_one_store_without_a_module_global() -> None:
    first = AdvisorApplicationResources.memory_single_worker(environment={})
    second = AdvisorApplicationResources.memory_single_worker(environment={})
    snapshot = ConfirmedResultCollectionSnapshot(
        collection_ref="confirmed:synthetic-application-resource",
        binding="synthetic-binding",
        snapshot_version="confirmed-synthetic-snapshot",
        items=(),
    )

    first.confirmed_result_collection_store.put(snapshot)

    assert first.collection_store_mode == MEMORY_SINGLE_WORKER
    assert isinstance(
        first.confirmed_result_collection_store,
        InMemoryConfirmedResultCollectionStore,
    )
    assert first.confirmed_result_collection_store.get(snapshot.collection_ref) == snapshot
    assert second.confirmed_result_collection_store.get(snapshot.collection_ref) is None
    assert first.confirmed_result_collection_store is not second.confirmed_result_collection_store


@pytest.mark.asyncio
async def test_application_preparation_store_enforces_lru_and_exact_ttl_boundary() -> None:
    now = 0.0
    resources = AdvisorApplicationResources.memory_single_worker(
        environment={},
        max_collections=2,
        ttl_seconds=30,
        monotonic_clock=lambda: now,
    )
    coordinator = _coordinator(resources)
    context = _security_context()

    first = await coordinator.prepare(_query(1), context)
    second = await coordinator.prepare(_query(2), context)
    assert (
        await resources.preparation_store.get_by_ref(
            first.preparation_ref,
            turn_ref=first.query.turn_ref,
            request_sha256=first.request_sha256,
        )
        is first
    )

    third = await coordinator.prepare(_query(3), context)

    assert (
        await resources.preparation_store.get_by_ref(
            second.preparation_ref,
            turn_ref=second.query.turn_ref,
            request_sha256=second.request_sha256,
        )
        is None
    )
    assert (
        await resources.preparation_store.get_by_ref(
            first.preparation_ref,
            turn_ref=first.query.turn_ref,
            request_sha256=first.request_sha256,
        )
        is first
    )
    assert (
        await resources.preparation_store.get_by_ref(
            third.preparation_ref,
            turn_ref=third.query.turn_ref,
            request_sha256=third.request_sha256,
        )
        is third
    )

    now = 30.0

    assert (
        await resources.preparation_store.get_for_turn(first.query.turn_ref, first.request_sha256)
        is None
    )
    assert (
        await resources.preparation_store.get_for_turn(third.query.turn_ref, third.request_sha256)
        is None
    )


@pytest.mark.asyncio
async def test_successful_complete_discards_preparation_and_turn_store_is_ttl_lru() -> None:
    now = 0.0
    resources = AdvisorApplicationResources.memory_single_worker(
        environment={},
        max_collections=2,
        ttl_seconds=30,
        monotonic_clock=lambda: now,
    )
    coordinator = _coordinator(resources)
    context = _security_context()
    model = FakeAdvisorModel(model_version="synthetic-resource-model-v1")

    async def complete(
        case_number: int,
    ) -> tuple[AdvisorPreparation, IntelligentAdvisorTurn]:
        preparation = await coordinator.prepare(_query(case_number), context)
        draft = await model.generate(preparation.model_input)
        turn = await coordinator.complete(
            preparation_ref=preparation.preparation_ref,
            query=preparation.query,
            context=context,
            draft=draft,
            model_version=model.model_version,
        )
        assert (
            await resources.preparation_store.get_by_ref(
                preparation.preparation_ref,
                turn_ref=preparation.query.turn_ref,
                request_sha256=preparation.request_sha256,
            )
            is None
        )
        return preparation, turn

    first_preparation, first_turn = await complete(1)
    second_preparation, _ = await complete(2)
    assert (
        await resources.turn_store.get(
            first_preparation.query.turn_ref, first_preparation.request_sha256
        )
        is first_turn
    )

    third_preparation, third_turn = await complete(3)

    assert (
        await resources.turn_store.get(
            second_preparation.query.turn_ref, second_preparation.request_sha256
        )
        is None
    )
    assert (
        await resources.turn_store.get(
            first_preparation.query.turn_ref, first_preparation.request_sha256
        )
        is first_turn
    )
    assert (
        await resources.turn_store.get(
            third_preparation.query.turn_ref, third_preparation.request_sha256
        )
        is third_turn
    )

    now = 30.0

    assert (
        await resources.turn_store.get(
            first_preparation.query.turn_ref, first_preparation.request_sha256
        )
        is None
    )
    assert (
        await resources.turn_store.get(
            third_preparation.query.turn_ref, third_preparation.request_sha256
        )
        is None
    )


@pytest.mark.parametrize("worker_count", [0, 2, -1, True, 1.0])
def test_memory_collection_store_rejects_non_single_worker_count(
    worker_count: object,
) -> None:
    with pytest.raises(AdvisorResourceConfigurationError) as raised:
        AdvisorApplicationResources.memory_single_worker(
            worker_count=worker_count,
            environment={},
        )

    assert raised.value.code == "ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED"


@pytest.mark.parametrize(
    "environment",
    [
        {"WEB_CONCURRENCY": "2"},
        {"WEB_CONCURRENCY": "invalid"},
        {"UVICORN_WORKERS": "3"},
        {"GUNICORN_CMD_ARGS": "--workers 2 --bind 127.0.0.1"},
        {"GUNICORN_CMD_ARGS": "-w4"},
        {"GUNICORN_CMD_ARGS": "--workers=0"},
        {"GUNICORN_CMD_ARGS": "--workers"},
    ],
)
def test_memory_collection_store_rejects_concurrent_environment(
    environment: Mapping[str, str],
) -> None:
    with pytest.raises(AdvisorResourceConfigurationError) as raised:
        AdvisorApplicationResources.memory_single_worker(environment=environment)

    assert raised.value.code == "ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED"


def test_memory_collection_store_accepts_explicit_single_worker_environment() -> None:
    resources = AdvisorApplicationResources.memory_single_worker(
        environment={
            "WEB_CONCURRENCY": "1",
            "UVICORN_WORKERS": "1",
            "GUNICORN_CMD_ARGS": "--workers=1 --bind 127.0.0.1",
        }
    )

    assert resources.collection_store_mode == MEMORY_SINGLE_WORKER


def test_local_mvp_launcher_pins_uvicorn_to_one_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, dict[str, object]]] = []
    monkeypatch.setenv("APP_ENV", "local_mvp")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-local-token-00000000000000")
    monkeypatch.setenv(
        "DB_URL",
        "postgresql+psycopg://synthetic@127.0.0.1/synthetic",
    )
    monkeypatch.setenv("DB_SSL_MODE", "disable")
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    monkeypatch.setattr("scripts.run_local_mvp.sys.platform", "linux")
    monkeypatch.setattr(
        "scripts.run_local_mvp.uvicorn.run",
        lambda app, **kwargs: calls.append((app, kwargs)),
    )

    assert run_local_mvp() == 0
    assert calls[0][0] == "apps.api.formal_main:app"
    assert calls[0][1]["workers"] == 1
    assert calls[0][1]["reload"] is False

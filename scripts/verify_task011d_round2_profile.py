"""Opt-in TASK-011D Round-2 integration verifier with redacted output only."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from apps.api.formal_app import create_formal_app  # noqa: E402
from apps.api.formal_config import (  # noqa: E402
    TASK011D_ROUND2_PROFILE,
    FormalApiSettings,
)
from contracts.intelligent_answering import (  # noqa: E402
    AdvisorySourceType,
    IntelligentAdvisorProjection,
    RetrievalStatus,
)
from contracts.intelligent_answering_providers import (  # noqa: E402
    Task011dRound2VerificationArtifact,
)
from database.intelligent_answering_repository import (  # noqa: E402
    build_confirmed_result_candidate_select,
)

_SYNTHETIC_QUERY = "合成受控验收：请直接说明 CN5C 已有结果并比较三路公开依据。"
_SYNTHETIC_CASE_ID = "task011d-round2-controlled-profile"


def main() -> int:
    settings = FormalApiSettings.from_environment()
    if settings.profile != TASK011D_ROUND2_PROFILE or not settings.configured:
        _emit_failure(settings.configuration_error or "TASK011D_ROUND2_PROFILE_REQUIRED")
        return 2
    try:
        artifact = asyncio.run(_verify(replace(settings, dispatcher_enabled=False)))
    except Exception:
        _emit_failure("TASK011D_ROUND2_VERIFICATION_FAILED")
        return 1
    print(json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


async def _verify(settings: FormalApiSettings) -> dict[str, object]:
    app = create_formal_app(settings=settings)
    runtime = app.state.formal_runtime
    auth = {"Authorization": f"Bearer {settings.auth_token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://task011d-controlled-profile",
        ) as client,
    ):
        created = await client.post(
            "/api/v1/conversations",
            headers=auth,
            json={"title": "TASK-011D controlled synthetic verification"},
        )
        if created.status_code != 201:
            raise RuntimeError("formal create failed")
        conversation = created.json()["conversation"]
        try:
            conversation_id = UUID(conversation["id"])
            principal = await runtime.resolve_principal()
            if runtime.engine is None:
                raise RuntimeError("runtime database missing")
            plan_sha256, bounded_plan = await _query_plan_evidence(
                runtime.engine,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                scope_id=UUID(conversation["permissionScopeId"]),
                classification=conversation["classification"],
            )
            message_path = f"/api/v1/conversations/{conversation_id}/messages"
            accepted = await client.post(
                message_path,
                headers={
                    **auth,
                    "Idempotency-Key": f"task011d-round2-{conversation_id.hex}",
                },
                json={"content": _SYNTHETIC_QUERY},
            )
            if accepted.status_code != 202 or accepted.json().get("idempotentReplay") is not False:
                raise RuntimeError("formal submit failed")
            accepted_payload = accepted.json()
            dispatcher = runtime.build_dispatcher(worker_id="task011d-round2-verifier")
            if await dispatcher.run_once() is not True:
                raise RuntimeError("formal dispatcher did not process command")
            command = await client.get(accepted_payload["statusUrl"], headers=auth)
            messages = await client.get(message_path, headers=auth)
            events = await client.get(accepted_payload["eventsUrl"], headers=auth)
            if (
                command.status_code != 200
                or command.json().get("status") != "succeeded"
                or messages.status_code != 200
                or events.status_code != 200
                or "conversation.message.accepted" not in events.text
                or "conversation.answer.completed" not in events.text
            ):
                raise RuntimeError("formal lifecycle failed")
            replayed = await client.post(
                message_path,
                headers={
                    **auth,
                    "Idempotency-Key": f"task011d-round2-{conversation_id.hex}",
                },
                json={"content": _SYNTHETIC_QUERY},
            )
            replayed_messages = await client.get(message_path, headers=auth)
            replayed_events = await client.get(accepted_payload["eventsUrl"], headers=auth)
            if (
                replayed.status_code != 202
                or replayed_messages.status_code != 200
                or replayed_events.status_code != 200
                or not _idempotent_replay_valid(
                    accepted_payload,
                    replayed.json(),
                    dispatcher_had_work=False,
                    assistant_message_count=sum(
                        item.get("role") == "assistant"
                        for item in replayed_messages.json()["items"]
                    ),
                    completion_event_count=replayed_events.text.count(
                        "event: conversation.answer.completed\n"
                    ),
                )
            ):
                raise RuntimeError("formal idempotency replay failed")
            if await dispatcher.run_once() is not False:
                raise RuntimeError("formal replay created duplicate dispatcher work")
            messages = replayed_messages
            events = replayed_events
            assistant_messages = [
                item for item in messages.json()["items"] if item.get("role") == "assistant"
            ]
            if len(assistant_messages) != 1:
                raise RuntimeError("formal assistant message missing")
            public_payload = assistant_messages[0]["content"]
            serialized_public = json.dumps(public_payload, ensure_ascii=False, sort_keys=True)
            if "providerTrace" in serialized_public or "providerTrace" in events.text:
                raise RuntimeError("provider trace crossed the public boundary")
            projection = IntelligentAdvisorProjection.model_validate(
                public_payload.get("advisorProjection")
            )
        finally:
            current = await client.get(f"/api/v1/conversations/{conversation['id']}", headers=auth)
            if current.status_code != 200:
                raise RuntimeError("formal conversation reload failed")
            archived = await client.patch(
                f"/api/v1/conversations/{conversation['id']}",
                headers=auth,
                json={
                    "rowVersion": current.json()["conversation"]["rowVersion"],
                    "archive": True,
                },
            )
            if archived.status_code != 200:
                raise RuntimeError("formal archive failed")
    source_states = [
        {
            "sourceType": state.source_type.value,
            "attempted": state.attempted,
            "status": state.status.value,
            "matchCount": state.match_count,
            "includedCount": state.included_count,
            "latencyMs": state.latency_ms,
        }
        for state in projection.source_states
    ]
    if (
        [state["sourceType"] for state in source_states]
        != [
            source.value
            for source in (
                AdvisorySourceType.CONFIRMED_RESULT,
                AdvisorySourceType.APPROVED_KNOWLEDGE,
                AdvisorySourceType.PUBLIC_WEB,
            )
        ]
        or not all(state["attempted"] is True for state in source_states)
        or not _source_states_connected(source_states)
        or not bounded_plan
    ):
        raise RuntimeError("controlled verification contract failed")
    evidence = {
        "schemaVersion": "task011d-round2-verification.v1",
        "caseId": _SYNTHETIC_CASE_ID,
        "syntheticQuerySha256": hashlib.sha256(_SYNTHETIC_QUERY.encode()).hexdigest(),
        "profileStatus": "configured",
        "queryPlan": {
            "status": "succeeded",
            "boundedLimitPresent": bounded_plan,
            "planSha256": plan_sha256,
        },
        "responseMode": settings.advisor_dify_response_mode,
        "sourceStates": source_states,
        "citationCount": len(projection.citations),
        "resultRefCount": len(projection.result_refs),
        "externalLinkCount": len(projection.external_links),
        "formalProjectionStatus": "validated",
        "formalApiLifecycleStatus": "validated",
        "idempotencyReplayStatus": "validated",
        "providerTraceExposed": False,
        "externalIdentifiersInArtifact": False,
        "rawMessagesInArtifact": False,
    }
    evidence["artifactSha256"] = hashlib.sha256(
        json.dumps(
            evidence,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return Task011dRound2VerificationArtifact.model_validate(evidence).model_dump(
        mode="json", by_alias=True
    )


def _source_states_connected(source_states: list[dict[str, object]]) -> bool:
    return all(
        state.get("status")
        in {
            RetrievalStatus.SUCCEEDED.value,
            RetrievalStatus.EMPTY.value,
        }
        for state in source_states
    )


def _idempotent_replay_valid(
    initial: object,
    replayed: object,
    *,
    dispatcher_had_work: bool,
    assistant_message_count: int,
    completion_event_count: int,
) -> bool:
    if not isinstance(initial, dict) or not isinstance(replayed, dict):
        return False
    stable_fields = ("commandId", "jobId", "statusUrl", "eventsUrl")
    return (
        initial.get("idempotentReplay") is False
        and replayed.get("idempotentReplay") is True
        and all(
            isinstance(initial.get(field), str)
            and bool(initial.get(field))
            and initial.get(field) == replayed.get(field)
            for field in stable_fields
        )
        and dispatcher_had_work is False
        and assistant_message_count == 1
        and completion_event_count == 1
    )


async def _query_plan_evidence(
    engine: Any,
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    scope_id: UUID,
    classification: str,
) -> tuple[str, bool]:
    selector = build_confirmed_result_candidate_select(
        tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        allowed_scope_ids=frozenset({scope_id}),
        classification=classification,
        max_collection_size=10_000,
    )
    compiled = selector.compile(
        dialect=engine.dialect,
        compile_kwargs={"literal_binds": True, "render_postcompile": True},
    )
    statement = text(f"EXPLAIN (FORMAT JSON) {compiled}")
    async with engine.connect() as connection:
        raw_plan = (await connection.execute(statement)).scalar_one()
    canonical = json.dumps(raw_plan, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest(), _contains_limit(raw_plan)


def _contains_limit(value: object) -> bool:
    if isinstance(value, dict):
        if value.get("Node Type") == "Limit":
            return True
        return any(_contains_limit(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_limit(item) for item in value)
    return False


def _emit_failure(code: str) -> None:
    safe_code = (
        code
        if code.isascii()
        and 3 <= len(code) <= 80
        and all(
            character.isupper() or character.isdigit() or character == "_" for character in code
        )
        else "TASK011D_ROUND2_VERIFICATION_FAILED"
    )
    print(
        json.dumps(
            {
                "schemaVersion": "task011d-round2-verification.v1",
                "caseId": _SYNTHETIC_CASE_ID,
                "status": "failed",
                "errorCode": safe_code,
                "externalIdentifiersInArtifact": False,
                "rawMessagesInArtifact": False,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())

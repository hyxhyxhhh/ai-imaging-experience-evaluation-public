"""Offline service proof for public-principal ordering, provenance, and isolation."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid5

import pytest

from contracts.feishu import (
    FeishuChatType,
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
    FeishuV2MessageReceiveEnvelope,
)
from imaging_domain import feishu_service as service_module
from imaging_domain.feishu_live import content_sha256
from imaging_domain.feishu_persistence import (
    FeishuAppBindingRecord,
    FeishuChatBindingRecord,
    FeishuIngressDraft,
    FeishuIngressRecord,
    FeishuIngressRegistration,
    FeishuPrincipalResolution,
)
from imaging_domain.feishu_service import FeishuInboundService
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord
from imaging_domain.persistence import RepositoryError
from provider_adapters.feishu_fake import normalize_sdk_message_receive
from tests.contracts.test_feishu_contracts import feishu_event_payload

TENANT_ID = UUID("43000000-0000-4000-8000-000000000001")
PUBLIC_USER_ID = UUID("43000000-0000-4000-8000-000000000002")
PUBLIC_SCOPE_ID = UUID("43000000-0000-4000-8000-000000000003")
NAMESPACE = UUID("43000000-0000-4000-8000-000000000004")


class _Repository:
    def __init__(self) -> None:
        self.app = FeishuAppBindingRecord(
            tenant_id=TENANT_ID,
            tenant_key="tenant_synthetic",
            app_id="cli_synthetic",
            bot_open_id="ou_synthetic_bot",
            audience_mode="tenant_s1_public",
            public_user_id=PUBLIC_USER_ID,
            public_permission_scope_id=PUBLIC_SCOPE_ID,
        )
        principal = TrustedPrincipalRecord(
            tenant_id=TENANT_ID,
            user_id=PUBLIC_USER_ID,
            display_name="Synthetic Public Principal",
            roles=("public_employee",),
            scopes=(
                PrincipalScopeRecord(
                    id=PUBLIC_SCOPE_ID,
                    name="Synthetic Public S1",
                    classification_clearance="S1",
                ),
            ),
        )
        self.resolution = FeishuPrincipalResolution(
            principal=principal,
            source=FeishuPrincipalSource.TENANT_S1_PUBLIC,
            decision=None,
        )
        self.principal_calls = 0
        self.group_calls = 0
        self.command_count = 0
        self.conversation_ids: list[UUID] = []
        self.records_by_event: dict[str, FeishuIngressRecord] = {}
        self.records_by_message: dict[str, FeishuIngressRecord] = {}
        self.content_by_event: dict[str, str | None] = {}
        self.chat_type_by_event: dict[str, str | None] = {}

    async def resolve_app(self, *, app_id: str) -> FeishuAppBindingRecord | None:
        return self.app if app_id == self.app.app_id else None

    async def register_event(
        self, *, draft: FeishuIngressDraft
    ) -> FeishuIngressRegistration:
        by_event = self.records_by_event.get(draft.event_id)
        if by_event is not None:
            return FeishuIngressRegistration(
                by_event, True, FeishuIngressDecision.EVENT_REPLAYED
            )
        if draft.message_id is not None:
            by_message = self.records_by_message.get(draft.message_id)
            if by_message is not None:
                return FeishuIngressRegistration(
                    by_message, True, FeishuIngressDecision.MESSAGE_REPLAYED
                )
        record = FeishuIngressRecord(
            id=draft.id,
            event_id=draft.event_id,
            message_id=draft.message_id,
            tenant_id=None,
            status=FeishuIngressStatus.RECEIVED,
            decision=None,
            trace_id=draft.trace_id,
            conversation_id=None,
            command_id=None,
            principal_source=None,
        )
        self.records_by_event[draft.event_id] = record
        self.content_by_event[draft.event_id] = draft.content_sha256
        self.chat_type_by_event[draft.event_id] = draft.chat_type
        if draft.message_id is not None:
            self.records_by_message[draft.message_id] = record
        return FeishuIngressRegistration(record, False)

    async def resolve_principal(
        self, *, app: FeishuAppBindingRecord, open_id: str
    ) -> FeishuPrincipalResolution:
        del app, open_id
        self.principal_calls += 1
        return self.resolution

    async def resolve_group(
        self, *, app: FeishuAppBindingRecord, chat_id: str
    ) -> FeishuChatBindingRecord | None:
        self.group_calls += 1
        return FeishuChatBindingRecord(
            tenant_id=app.tenant_id,
            app_id=app.app_id,
            chat_id=chat_id,
            internal=True,
        )

    async def ensure_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        app_id: str,
        chat_id: str,
        chat_type: FeishuChatType,
        conversation_id: UUID,
        title: str,
        created_at: datetime,
    ) -> UUID:
        del principal, app_id, chat_id, chat_type, title, created_at
        self.conversation_ids.append(conversation_id)
        return conversation_id

    async def mark_decision(
        self,
        *,
        ingress_id: UUID,
        tenant_id: UUID | None,
        status: FeishuIngressStatus,
        decision: FeishuIngressDecision,
        processed_at: datetime,
        conversation_id: UUID | None = None,
        command_id: UUID | None = None,
        principal_source: FeishuPrincipalSource | None = None,
        content_sha256: str | None = None,
    ) -> FeishuIngressRecord:
        del processed_at
        current = next(
            record for record in self.records_by_event.values() if record.id == ingress_id
        )
        updated = replace(
            current,
            tenant_id=tenant_id,
            status=status,
            decision=decision,
            conversation_id=conversation_id,
            command_id=command_id,
            principal_source=principal_source,
        )
        for event_id, record in tuple(self.records_by_event.items()):
            if record.id == ingress_id:
                self.records_by_event[event_id] = updated
        if updated.message_id is not None:
            self.records_by_message[updated.message_id] = updated
        if content_sha256 is not None:
            self.content_by_event[updated.event_id] = content_sha256
        return updated

    def evidence_matches(self, *, challenge_sha256: str, chat_type: str) -> int:
        return sum(
            record.status is FeishuIngressStatus.COMMAND_SUBMITTED
            and record.decision is FeishuIngressDecision.ACCEPTED
            and self.content_by_event[event_id] == challenge_sha256
            and self.chat_type_by_event[event_id] == chat_type
            for event_id, record in self.records_by_event.items()
        )


class _UnitOfWork:
    def __init__(self, repository: _Repository) -> None:
        self.feishu = repository
        self.conversations = cast(Any, object())
        self.jobs = cast(Any, object())

    async def __aenter__(self) -> _UnitOfWork:
        return self

    async def __aexit__(self, *args: object) -> None:
        del args

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def add_outbox_event(self, **kwargs: object) -> UUID:
        del kwargs
        return uuid5(NAMESPACE, "outbox")


def _service(repository: _Repository) -> FeishuInboundService:
    return FeishuInboundService(
        cast(Any, lambda: _UnitOfWork(repository)),
        now=lambda: datetime(2026, 8, 12, 12, 0, tzinfo=UTC),
    )


def _event(
    *,
    event_id: str,
    message_id: str,
    chat_id: str,
    sender_type: str = "user",
    sender_tenant: str = "tenant_synthetic",
    group: bool = False,
    mentioned: bool = False,
) -> FeishuV2MessageReceiveEnvelope:
    payload = deepcopy(feishu_event_payload())
    payload["header"]["event_id"] = event_id  # type: ignore[index]
    sender = payload["event"]["sender"]  # type: ignore[index]
    sender["sender_type"] = sender_type
    sender["tenant_key"] = sender_tenant
    message = payload["event"]["message"]  # type: ignore[index]
    message["message_id"] = message_id
    message["chat_id"] = chat_id
    if group:
        message["chat_type"] = "group"
        if mentioned:
            message["content"] = '{"text":"@_user_1 approved knowledge"}'
            message["mentions"] = [
                {
                    "key": "@_user_1",
                    "id": {"open_id": "ou_synthetic_bot"},
                    "name": "Synthetic Bot",
                    "tenant_key": "tenant_synthetic",
                }
            ]
    return normalize_sdk_message_receive(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sender_type", "sender_tenant", "decision"),
    [
        ("user", "tenant_other", FeishuIngressDecision.CROSS_TENANT),
        ("bot", "tenant_synthetic", FeishuIngressDecision.BOT_SENDER),
        ("app", "tenant_synthetic", FeishuIngressDecision.APP_SENDER),
    ],
)
async def test_untrusted_sender_is_rejected_before_public_principal_query(
    sender_type: str,
    sender_tenant: str,
    decision: FeishuIngressDecision,
) -> None:
    repository = _Repository()
    ack = await _service(repository).receive(
        _event(
            event_id=f"evt_{decision.value}",
            message_id=f"om_{decision.value}",
            chat_id="oc_direct",
            sender_type=sender_type,
            sender_tenant=sender_tenant,
        )
    )
    assert ack.decision is decision
    assert repository.principal_calls == 0
    assert next(iter(repository.records_by_event.values())).principal_source is None


@pytest.mark.asyncio
async def test_unmentioned_group_is_filtered_before_public_principal_query() -> None:
    repository = _Repository()
    ack = await _service(repository).receive(
        _event(
            event_id="evt_group_unmentioned",
            message_id="om_group_unmentioned",
            chat_id="oc_group",
            group=True,
        )
    )
    assert ack.decision is FeishuIngressDecision.GROUP_NOT_MENTIONED
    assert repository.group_calls == 1
    assert repository.principal_calls == 0


@pytest.mark.asyncio
async def test_accepted_direct_and_explicit_group_use_formal_content_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _Repository()

    async def submit(
        *args: object, **kwargs: object
    ) -> tuple[SimpleNamespace, object, bool]:
        del args
        repository.command_count += 1
        return SimpleNamespace(id=uuid5(NAMESPACE, str(kwargs["content"]))), object(), False

    monkeypatch.setattr(service_module, "submit_formal_message_in_uow", submit)
    direct_text = "TASK011A-LIVE-DIRECT:" + "e" * 64
    group_text = "TASK011A-LIVE-GROUP:" + "f" * 64
    direct = _event(
        event_id="evt_live_direct",
        message_id="om_live_direct",
        chat_id="oc_direct",
    )
    direct.event.message.content = '{"text":"' + direct_text + '"}'
    group = _event(
        event_id="evt_live_group",
        message_id="om_live_group",
        chat_id="oc_group",
        group=True,
        mentioned=True,
    )
    group.event.message.content = '{"text":"@_user_1 ' + group_text + '"}'

    direct_ack = await _service(repository).receive(direct)
    group_ack = await _service(repository).receive(group)
    direct_replay = await _service(repository).receive(direct)
    group_replay = await _service(repository).receive(group)

    assert direct_ack.status == group_ack.status == "accepted"
    assert direct_replay.status == group_replay.status == "replayed"
    assert direct_ack.conversation_id != group_ack.conversation_id
    assert repository.command_count == 2
    assert repository.evidence_matches(
        challenge_sha256=content_sha256(direct_text),
        chat_type="p2p",
    ) == 1
    assert repository.evidence_matches(
        challenge_sha256=content_sha256(group_text),
        chat_type="group",
    ) == 1

    unmentioned = _event(
        event_id="evt_live_group_unmentioned",
        message_id="om_live_group_unmentioned",
        chat_id="oc_group",
        group=True,
    )
    unmentioned.event.message.content = '{"text":"' + group_text + '"}'
    rejected = await _service(repository).receive(unmentioned)
    assert rejected.decision is FeishuIngressDecision.GROUP_NOT_MENTIONED
    assert repository.evidence_matches(
        challenge_sha256=content_sha256(group_text),
        chat_type="group",
    ) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("commit_fails", [False, True])
async def test_direct_acceptance_wakes_outbound_only_after_successful_commit(
    monkeypatch: pytest.MonkeyPatch,
    commit_fails: bool,
) -> None:
    repository = _Repository()
    events: list[str] = []

    class OrderingUnitOfWork(_UnitOfWork):
        async def commit(self) -> None:
            events.append("commit")
            if commit_fails:
                raise RepositoryError(
                    "REPOSITORY_OPERATION_FAILED",
                    "Persistence operation failed.",
                )
            events.append("committed")

    async def submit(
        *args: object, **kwargs: object
    ) -> tuple[SimpleNamespace, object, bool]:
        del args, kwargs
        return SimpleNamespace(id=uuid5(NAMESPACE, "committed-direct")), object(), False

    async def wake() -> None:
        events.append("wake")

    monkeypatch.setattr(service_module, "submit_formal_message_in_uow", submit)
    service = FeishuInboundService(
        cast(Any, lambda: OrderingUnitOfWork(repository)),
        now=lambda: datetime(2026, 8, 12, 12, 0, tzinfo=UTC),
        after_command_submission=wake,
    )
    operation = service.receive(
        _event(
            event_id=f"evt_commit_{commit_fails}",
            message_id=f"om_commit_{commit_fails}",
            chat_id="oc_direct",
        )
    )

    if commit_fails:
        with pytest.raises(RepositoryError):
            await operation
        assert events == ["commit"]
    else:
        acknowledgement = await operation
        assert acknowledgement.status == "accepted"
        assert events == ["commit", "committed", "wake"]

@pytest.mark.asyncio
async def test_public_principal_keeps_direct_chats_isolated_and_replay_single_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _Repository()

    async def submit(
        *args: object, **kwargs: object
    ) -> tuple[SimpleNamespace, object, bool]:
        del args
        idempotency_key = str(kwargs["idempotency_key"])
        repository.command_count += 1
        return SimpleNamespace(id=uuid5(NAMESPACE, idempotency_key)), object(), False

    monkeypatch.setattr(service_module, "submit_formal_message_in_uow", submit)
    service = _service(repository)
    first = _event(
        event_id="evt_public_first",
        message_id="om_public_first",
        chat_id="oc_employee_a_direct",
    )
    second = _event(
        event_id="evt_public_second",
        message_id="om_public_second",
        chat_id="oc_employee_b_direct",
    )
    first_ack = await service.receive(first)
    second_ack = await service.receive(second)
    replay_ack = await service.receive(second)

    assert first_ack.status == second_ack.status == "accepted"
    assert replay_ack.status == "replayed"
    assert repository.command_count == 2
    assert len(set(repository.conversation_ids)) == 2
    accepted = list(repository.records_by_message.values())
    assert {record.principal_source for record in accepted} == {
        FeishuPrincipalSource.TENANT_S1_PUBLIC
    }

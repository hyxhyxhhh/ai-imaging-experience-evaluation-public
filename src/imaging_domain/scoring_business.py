"""Dify business-capability adapter backed by approved PostgreSQL scoring facts."""

from __future__ import annotations

from uuid import UUID

from contracts.business import (
    BusinessCapability,
    BusinessCapabilityResult,
    BusinessResultStatus,
    EvidenceRef,
    PreviewRow,
    capability_accepts_intent,
)
from contracts.orchestration import (
    SUCCESS_VIEWS_BY_INTENT,
    ContextUpdates,
    ControlledPageContext,
    QueryIntent,
    QueryPlan,
    UiView,
)
from imaging_domain.formal_persistence import FormalUnitOfWorkFactory
from imaging_domain.persistence import EntityNotFoundError


class PostgresScoringBusinessCapabilityGateway:
    def __init__(
        self,
        *,
        uow_factory: FormalUnitOfWorkFactory,
        tenant_key: str,
        user_key: str,
        require_turn_binding: bool = False,
    ) -> None:
        self._uow_factory = uow_factory
        self._tenant_key = tenant_key
        self._user_key = user_key
        self._require_turn_binding = require_turn_binding

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        if not capability_accepts_intent(capability=capability, intent=query_plan.intent):
            raise ValueError("sourceCapability does not support queryIntent")
        if capability in {BusinessCapability.RUN_ANALYZE, BusinessCapability.REPORT_FACTS}:
            return _insufficient(capability, query_plan, turn_ref)
        if (
            capability is BusinessCapability.CONTEXT_READ
            and query_plan.intent is QueryIntent.RUN_STATUS
        ):
            return await self._run_status(
                query_plan=query_plan,
                conversation_ref=conversation_ref,
                turn_ref=turn_ref,
            )
        query_kind = _query_kind(capability)
        view = _ui_view(capability, query_plan.intent)
        if view not in SUCCESS_VIEWS_BY_INTENT[query_plan.intent]:
            return _insufficient(capability, query_plan, turn_ref)
        subjects = _canonical_subjects(tuple(item.raw_mention for item in query_plan.subjects))
        if capability is BusinessCapability.SCORE_QUERY and not subjects:
            return _insufficient(capability, query_plan, turn_ref)
        async with self._uow_factory() as uow:
            principal = await uow.principals.resolve_local_principal(
                tenant_key=self._tenant_key,
                user_key=self._user_key,
            )
            try:
                persisted = await uow.scoring.create_authoritative_result(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    allowed_scope_ids=principal.allowed_scope_ids,
                    query_kind=query_kind,
                    subjects=subjects,
                )
            except EntityNotFoundError:
                return _insufficient(capability, query_plan, turn_ref)
            if self._require_turn_binding:
                await uow.dify_turns.bind_result(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_ref=conversation_ref,
                    turn_ref=turn_ref,
                    source_capability=capability.value,
                    query_intent=query_plan.intent.value,
                    result_id=UUID(persisted.result_id),
                )
            await uow.commit()
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.OK,
            result_ref=persisted.result_id,
            summary_facts={
                "scoreSemantics": "base_tier_only",
                "availableCount": sum(
                    item.availability.value == "available" for item in persisted.items
                ),
                "unavailableCount": sum(
                    item.availability.value == "score_unavailable" for item in persisted.items
                ),
                "limitation": persisted.limitation,
            },
            preview_rows=[
                PreviewRow(
                    values={
                        "subject": item.subject,
                        "runLabel": item.run_label,
                        "maximumDroppedFrames": item.maximum_dropped_frames,
                        "baseTierScore": item.base_tier_score,
                        "availability": item.availability.value,
                    }
                )
                for item in persisted.items
            ],
            evidence_refs=[
                EvidenceRef(
                    evidence_id=evidence.evidence_id,
                    kind="workbook_source",
                    source_ref=evidence.source_id,
                    locator=evidence.locator,
                )
                for evidence in persisted.evidence
            ],
            context_updates=ContextUpdates(
                selected_score_result_id=persisted.result_id,
                selected_view=view,
                rule_version_ref=persisted.rule_version,
            ),
            ui_view=view,
        )

    async def _run_status(
        self,
        *,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        async with self._uow_factory() as uow:
            principal = await uow.principals.resolve_local_principal(
                tenant_key=self._tenant_key,
                user_key=self._user_key,
            )
            try:
                turn = await uow.dify_turns.get_for_context(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_ref=conversation_ref,
                    turn_ref=turn_ref,
                )
                command = await uow.jobs.get(
                    tenant_id=principal.tenant_id,
                    job_id=turn.id,
                )
                raw_page_context = command.payload.get("pageContext")
                page_context = (
                    ControlledPageContext.model_validate(raw_page_context)
                    if raw_page_context is not None
                    else None
                )
                active_run_ref = (
                    page_context.active_run_ref if page_context is not None else None
                )
                if (
                    active_run_ref is None
                    or query_plan.run_ref is None
                    or query_plan.run_ref.mode != "active"
                    or query_plan.run_ref.raw_mention != active_run_ref
                ):
                    return _insufficient(BusinessCapability.CONTEXT_READ, query_plan, turn_ref)
                target_job_id = UUID(active_run_ref)
                job = await uow.jobs.get(
                    tenant_id=principal.tenant_id,
                    job_id=target_job_id,
                )
                if (
                    job.payload.get("ownerUserId") != str(principal.user_id)
                    or job.payload.get("conversationId") != str(turn.conversation_id)
                ):
                    return _insufficient(BusinessCapability.CONTEXT_READ, query_plan, turn_ref)
                await uow.dify_turns.bind_run_status(
                    tenant_id=principal.tenant_id,
                    owner_user_id=principal.user_id,
                    conversation_ref=conversation_ref,
                    turn_ref=turn_ref,
                    job_id=job.id,
                )
                await uow.commit()
            except (EntityNotFoundError, ValueError):
                return _insufficient(BusinessCapability.CONTEXT_READ, query_plan, turn_ref)
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=BusinessCapability.CONTEXT_READ,
            query_intent=QueryIntent.RUN_STATUS,
            status=BusinessResultStatus.OK,
            result_ref=str(job.id),
            summary_facts={
                "commandId": str(job.id),
                "status": job.status,
                "attempt": job.attempt,
                "maxAttempts": job.max_attempts,
                "errorCode": job.error_code,
            },
            context_updates=ContextUpdates(
                active_run_ref=str(job.id),
                selected_view=UiView.RUN_STATUS,
            ),
            ui_view=UiView.RUN_STATUS,
        )


def _insufficient(
    capability: BusinessCapability,
    query_plan: QueryPlan,
    turn_ref: str,
) -> BusinessCapabilityResult:
    return BusinessCapabilityResult(
        turn_ref=turn_ref,
        source_capability=capability,
        query_intent=query_plan.intent,
        status=BusinessResultStatus.INSUFFICIENT,
        ui_view=UiView.TEXT,
    )


def _query_kind(capability: BusinessCapability) -> str:
    return {
        BusinessCapability.CONTEXT_READ: "explanation",
        BusinessCapability.SCORE_QUERY: "score",
        BusinessCapability.COMPARISON_QUERY: "comparison",
        BusinessCapability.SCORE_EXPLAIN: "explanation",
        BusinessCapability.QUALITY_QUERY: "quality",
    }[capability]


def _ui_view(capability: BusinessCapability, intent: QueryIntent) -> UiView:
    if capability is BusinessCapability.CONTEXT_READ:
        if intent is QueryIntent.RUN_STATUS:
            return UiView.RUN_STATUS
        return UiView.RULE_ANSWER if intent is QueryIntent.RULE_QUERY else UiView.TEXT
    return {
        BusinessCapability.SCORE_QUERY: (
            UiView.SCORE_DETAIL if intent is QueryIntent.SCORE_DETAIL else UiView.SCORE_OVERVIEW
        ),
        BusinessCapability.COMPARISON_QUERY: UiView.COMPARISON_CHART,
        BusinessCapability.SCORE_EXPLAIN: UiView.SCORE_DETAIL,
        BusinessCapability.QUALITY_QUERY: UiView.QUALITY_SUMMARY,
    }[capability]


def _canonical_subjects(raw_mentions: tuple[str, ...]) -> tuple[str, ...]:
    aliases = {
        "vivo v60": "VIVO V60",
        "v60": "VIVO V60",
        "cn7c": "CN7C",
        "cn5c": "CN5C",
        "reno15": "Reno15 5G",
        "reno15 5g": "Reno15 5G",
        "reno 15": "Reno15 5G",
    }
    resolved: list[str] = []
    for mention in raw_mentions:
        normalized = " ".join(mention.casefold().split())
        subject = aliases.get(normalized)
        if subject is not None and subject not in resolved:
            resolved.append(subject)
    return tuple(resolved)

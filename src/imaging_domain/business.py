"""Business capability boundary and process-local synthetic result repository."""

from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Protocol
from uuid import uuid4

from pydantic import ValidationError

from contracts.business import (
    BusinessCapability,
    BusinessCapabilityResult,
    BusinessResultSnapshot,
    BusinessResultStatus,
    ClarificationData,
    ComparisonChartData,
    ComparisonSeriesItem,
    QualityIssue,
    QualitySummaryData,
    RunStatusData,
    ScoreOverviewData,
    capability_accepts_intent,
)
from contracts.orchestration import AssistantPayload, ContextUpdates, QueryPlan, UiView
from imaging_domain.errors import DomainError


class BusinessResultRepository(Protocol):
    def put(self, *, owner_ref: str, snapshot: BusinessResultSnapshot) -> None: ...

    def get(self, *, owner_ref: str, result_ref: str) -> BusinessResultSnapshot | None: ...

    def validates_payload(
        self, *, owner_ref: str, expected_turn_ref: str, payload: AssistantPayload
    ) -> bool: ...


class BusinessCapabilityGateway(Protocol):
    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult: ...


class UnavailableBusinessCapabilityGateway:
    """Fail-safe formal boundary used until deterministic capabilities exist.

    It deliberately returns no facts, references, result snapshot or synthetic
    payload.  An approved source library does not imply that a capability has
    executed or that a score exists.
    """

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        del conversation_ref
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.INSUFFICIENT,
            ui_view=UiView.TEXT,
        )


class InMemoryBusinessResultRepository:
    """Synthetic result snapshots only; process restart clears all records."""

    def __init__(self) -> None:
        self._records: dict[str, tuple[str, BusinessResultSnapshot]] = {}
        self._lock = RLock()

    def put(self, *, owner_ref: str, snapshot: BusinessResultSnapshot) -> None:
        try:
            validated_snapshot = BusinessResultSnapshot.model_validate(
                snapshot.model_dump(mode="python")
            )
        except ValidationError as exc:
            raise DomainError(
                code="BUSINESS_RESULT_INVALID",
                message="结构化业务结果未通过契约校验。",
                status_code=502,
                diagnostic_exception_type=type(exc).__name__,
            ) from exc
        with self._lock:
            if validated_snapshot.result_ref in self._records:
                raise DomainError(
                    code="RESULT_REF_CONFLICT",
                    message="结构化结果引用发生冲突。",
                    status_code=409,
                    diagnostic_exception_type="ResultReferenceConflictError",
                )
            self._records[validated_snapshot.result_ref] = (
                owner_ref,
                validated_snapshot.model_copy(deep=True),
            )

    def get(self, *, owner_ref: str, result_ref: str) -> BusinessResultSnapshot | None:
        with self._lock:
            record = self._records.get(result_ref)
        if record is None or record[0] != owner_ref:
            return None
        return record[1].model_copy(deep=True)

    def validates_payload(
        self, *, owner_ref: str, expected_turn_ref: str, payload: AssistantPayload
    ) -> bool:
        if payload.turn_ref != expected_turn_ref:
            return False
        if payload.result_ref is None:
            return payload.context_updates.is_empty()
        snapshot = self.get(owner_ref=owner_ref, result_ref=payload.result_ref)
        if snapshot is None or _is_stale(snapshot):
            return False
        return bool(
            snapshot.turn_ref == expected_turn_ref
            and snapshot.query_intent is payload.intent
            and capability_accepts_intent(
                capability=snapshot.source_capability,
                intent=snapshot.query_intent,
            )
            and snapshot.ui_view is payload.ui_view
            and snapshot.context_updates == payload.context_updates
            and snapshot.status.value == payload.status.value
        )

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


class FakeBusinessCapabilityGateway:
    """Creates explicitly synthetic, non-business result snapshots."""

    def __init__(self, repository: BusinessResultRepository) -> None:
        self._repository = repository

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        if not capability_accepts_intent(
            capability=capability,
            intent=query_plan.intent,
        ):
            raise DomainError(
                code="BUSINESS_CAPABILITY_INTENT_MISMATCH",
                message="业务能力与查询意图不匹配。",
                status_code=422,
            )
        snapshot = self._build_snapshot(
            capability=capability,
            query_plan=query_plan,
            turn_ref=turn_ref,
        )
        self._repository.put(owner_ref=conversation_ref, snapshot=snapshot)
        clarification = snapshot.status is BusinessResultStatus.CLARIFICATION_REQUIRED
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=snapshot.status,
            result_ref=snapshot.result_ref,
            summary_facts=(
                {}
                if clarification
                else {"fixtureType": "synthetic", "resultKind": snapshot.data.kind}
            ),
            preview_rows=[],
            evidence_refs=snapshot.evidence_refs,
            context_updates=snapshot.context_updates,
            ui_view=snapshot.ui_view,
        )

    @staticmethod
    def _build_snapshot(
        *, capability: BusinessCapability, query_plan: QueryPlan, turn_ref: str
    ) -> BusinessResultSnapshot:
        now = datetime.now(UTC)
        suffix = uuid4().hex
        if query_plan.missing_fields or capability is BusinessCapability.CONTEXT_READ:
            result_ref = f"clarification-synthetic-{suffix}"
            updates = ContextUpdates()
            return BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref=turn_ref,
                source_capability=capability,
                query_intent=query_plan.intent,
                status=BusinessResultStatus.CLARIFICATION_REQUIRED,
                ui_view=UiView.TEXT,
                title="需要补充信息",
                synthetic=True,
                data=ClarificationData(
                    prompt="请补充当前测试任务和待分析主体后继续。",
                    missing_fields=query_plan.missing_fields or ["activeRunRef", "subject"],
                ),
                context_updates=updates,
                generated_at=now,
                expires_at=now + timedelta(hours=1),
            )
        if capability is BusinessCapability.COMPARISON_QUERY:
            result_ref = f"comparison-synthetic-{suffix}"
            updates = ContextUpdates(
                selected_comparison_id=result_ref,
                selected_view=UiView.COMPARISON_CHART,
            )
            return BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref=turn_ref,
                source_capability=capability,
                query_intent=query_plan.intent,
                status=BusinessResultStatus.OK,
                ui_view=UiView.COMPARISON_CHART,
                title="Synthetic 竞品对比结构",
                synthetic=True,
                data=ComparisonChartData(
                    metric_label="Synthetic 指标",
                    unit="synthetic-unit",
                    series=[
                        ComparisonSeriesItem(subject="Synthetic-A", value=76),
                        ComparisonSeriesItem(subject="Synthetic-B", value=83),
                    ],
                ),
                context_updates=updates,
                generated_at=now,
                expires_at=now + timedelta(hours=1),
            )
        if capability in {BusinessCapability.QUALITY_QUERY, BusinessCapability.RUN_ANALYZE}:
            result_ref = f"quality-synthetic-{suffix}"
            updates = ContextUpdates(selected_view=UiView.QUALITY_SUMMARY)
            return BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref=turn_ref,
                source_capability=capability,
                query_intent=query_plan.intent,
                status=BusinessResultStatus.OK,
                ui_view=UiView.QUALITY_SUMMARY,
                title="Synthetic 质量检查结构",
                synthetic=True,
                data=QualitySummaryData(
                    issues=[
                        QualityIssue(
                            code="SYNTHETIC-MISSING-FIELD",
                            severity="warning",
                            title="Synthetic 字段缺失",
                            detail="仅用于验证质量问题列表组件，不代表真实工作簿结论。",
                        )
                    ]
                ),
                context_updates=updates,
                generated_at=now,
                expires_at=now + timedelta(hours=1),
            )

        if capability is BusinessCapability.REPORT_FACTS:
            result_ref = f"clarification-synthetic-{suffix}"
            return BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref=turn_ref,
                source_capability=capability,
                query_intent=query_plan.intent,
                status=BusinessResultStatus.CLARIFICATION_REQUIRED,
                ui_view=UiView.TEXT,
                title="需要补充信息",
                synthetic=True,
                data=ClarificationData(
                    prompt="Synthetic 报告事实能力尚未实现，请补充后续任务引用。",
                    missing_fields=["activeRunRef"],
                ),
                generated_at=now,
                expires_at=now + timedelta(hours=1),
            )

        result_ref = f"score-synthetic-{suffix}"
        updates = ContextUpdates(
            selected_score_result_id=result_ref,
            selected_view=UiView.SCORE_OVERVIEW,
        )
        return BusinessResultSnapshot(
            result_ref=result_ref,
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.OK,
            ui_view=UiView.SCORE_OVERVIEW,
            title="Synthetic 分数总览结构",
            synthetic=True,
            data=ScoreOverviewData(
                label="Synthetic 展示值",
                value=83,
                scale=100,
                summary="仅用于验证类型化结果视图，不代表真实评分或业务结论。",
            ),
            context_updates=updates,
            generated_at=now,
            expires_at=now + timedelta(hours=1),
        )


def get_business_result_or_error(
    *, repository: BusinessResultRepository, owner_ref: str, result_ref: str
) -> BusinessResultSnapshot:
    snapshot = repository.get(owner_ref=owner_ref, result_ref=result_ref)
    if snapshot is None:
        raise DomainError(
            code="RESULT_NOT_FOUND",
            message="结构化结果不存在或不可访问。",
            status_code=404,
        )
    if _is_stale(snapshot):
        raise DomainError(
            code="RESULT_STALE",
            message="结构化结果已过期，请重新发起查询。",
            status_code=410,
        )
    return snapshot


def render_business_result_answer(snapshot: BusinessResultSnapshot) -> str:
    """Render public business-result prose only from the validated backend snapshot."""

    data = snapshot.data
    if isinstance(data, ScoreOverviewData):
        if data.value is None:
            return f"{data.label}：当前结果没有可展示分值。"
        scale = f" / {_format_number(data.scale)}" if data.scale is not None else ""
        return f"{data.label}：{_format_number(data.value)}{scale}。"
    if isinstance(data, ComparisonChartData):
        values = "；".join(
            f"{item.subject} {_format_number(item.value)}" for item in data.series
        )
        return f"{data.metric_label}对比结果：{values}；单位：{data.unit}。"
    if isinstance(data, QualitySummaryData):
        if not data.issues:
            return "质量检查完成，当前结果没有质量问题记录。"
        titles = "；".join(issue.title for issue in data.issues)
        return f"质量检查发现 {len(data.issues)} 项问题：{titles}。"
    if isinstance(data, RunStatusData):
        return f"当前运行状态：{data.status}，已执行 {data.attempt} 次。"
    fields = "、".join(data.missing_fields)
    return f"{data.prompt} 需补充：{fields}。"


def business_result_limitations(snapshot: BusinessResultSnapshot) -> list[str]:
    """Do not preserve Provider-authored prose beside an authoritative result."""

    if not snapshot.synthetic:
        return []
    return [
        "Synthetic 结果仅验证编排、契约和界面，不代表真实工作簿或正式评分。",
        "结果保存在进程内存中，服务重启后清空。",
    ]


def _is_stale(snapshot: BusinessResultSnapshot) -> bool:
    return snapshot.expires_at is not None and snapshot.expires_at <= datetime.now(UTC)


def _format_number(value: float) -> str:
    return format(value, ".15g")

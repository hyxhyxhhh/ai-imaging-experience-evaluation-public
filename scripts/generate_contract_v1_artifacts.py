"""Generate deterministic synthetic fixtures and JSON Schema for TASK-002."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from contracts.domain_v1.agent import (
    AgentConclusionV1,
    AgentEvidenceCatalogEntryV1,
    AgentFindingV1,
    AgentFormulaCatalogEntryV1,
    AgentFormulaReferenceV1,
    AgentOutputV1,
    AgentReferenceCatalogV1,
    AgentRuleCatalogEntryV1,
    AgentRuleReferenceV1,
    AgentScoreResultCatalogEntryV1,
)
from contracts.domain_v1.conversation import (
    AssistantAnswerContentV1,
    ConversationV1,
    MessageV1,
)
from contracts.domain_v1.dify import (
    DifyAnswerV1,
    DifyChatRequestV1,
    DifyProviderProvenanceV1,
)
from contracts.domain_v1.events import DomainEventV1
from contracts.domain_v1.evidence import EvidenceV1, SheetCellLocatorV1
from contracts.domain_v1.knowledge import (
    KnowledgeExportFileV1,
    KnowledgeExportManifestV1,
    ManifestIntegrityV1,
    calculate_content_set_hash,
)
from contracts.domain_v1.routing import AgentRouteV1, ParsedQueryV1
from contracts.domain_v1.scoring import (
    ExpressionSnapshotV1,
    FormulaDefinitionV1,
    FormulaFallbackV1,
    FormulaScopeV1,
    FormulaSourceV1,
    FormulaVariableDefinitionV1,
    FormulaWeightV1,
    RoundingRuleV1,
    ScoreItemV1,
    ScoreResultV1,
    ScoreVariableValueV1,
    UnitRuleV1,
    calculate_expression_hash,
)
from contracts.models import Citation

DEFAULT_OUTPUT = Path("tests/fixtures/contracts/v1")
FIXED_TIME = datetime.fromisoformat("2026-08-06T00:00:00+00:00")

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "agent-output": AgentOutputV1,
    "agent-reference-catalog": AgentReferenceCatalogV1,
    "agent-route": AgentRouteV1,
    "conversation": ConversationV1,
    "dify-answer": DifyAnswerV1,
    "dify-chat-request": DifyChatRequestV1,
    "domain-event": DomainEventV1,
    "evidence": EvidenceV1,
    "formula-definition": FormulaDefinitionV1,
    "knowledge-export-manifest": KnowledgeExportManifestV1,
    "message": MessageV1,
    "parsed-query": ParsedQueryV1,
    "score-result": ScoreResultV1,
}


def _json(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _model_json(model: BaseModel) -> bytes:
    return _json(model.model_dump(mode="json", by_alias=True))


def _json_line(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    ).encode("utf-8")


def _formula_source() -> FormulaSourceV1:
    return FormulaSourceV1(
        document_id="document-synthetic-formula",
        document_version="SYNTHETIC-1",
        locator={
            "kind": "document_section",
            "section": "Synthetic formula contract section",
            "page": 1,
        },
    )


def _expression() -> ExpressionSnapshotV1:
    expression = "weighted_sum(synthetic_a, synthetic_b)"
    return ExpressionSnapshotV1(
        expression=expression,
        expression_hash=calculate_expression_hash(expression),
    )


def _formula(*, conflict: bool = False) -> FormulaDefinitionV1:
    return FormulaDefinitionV1(
        id="formula-synthetic-001",
        version="SYNTHETIC-1",
        scope=FormulaScopeV1(
            stage="pre_capture",
            scenario_ref="scenario-synthetic-001",
            product_line="SYNTHETIC-PRODUCT-LINE",
        ),
        authoritative_source=_formula_source(),
        quote_hash="2" * 64,
        display_text="Synthetic weighted expression; contract fixture only.",
        expression_snapshot=_expression(),
        variables=[
            FormulaVariableDefinitionV1(
                name="synthetic_a",
                value_type="decimal",
                unit="synthetic_unit",
                description="Synthetic input A.",
            ),
            FormulaVariableDefinitionV1(
                name="synthetic_b",
                value_type="decimal",
                unit="synthetic_unit",
                description="Synthetic input B.",
            ),
        ],
        unit_rules=[
            UnitRuleV1(
                variable="synthetic_a",
                allowed_units=["synthetic_unit"],
                normalized_unit="synthetic_unit",
            ),
            UnitRuleV1(
                variable="synthetic_b",
                allowed_units=["synthetic_unit"],
                normalized_unit="synthetic_unit",
            ),
        ],
        weights=[
            FormulaWeightV1(variable="synthetic_a", value=Decimal("0.25")),
            FormulaWeightV1(variable="synthetic_b", value=Decimal("0.75")),
        ],
        fallback=FormulaFallbackV1(
            behavior="score_unavailable",
            reason_code="synthetic-input-unavailable",
        ),
        rounding=RoundingRuleV1(
            mode="half_up",
            decimal_places=3,
            application_order=1,
        ),
        verification_status="unverified" if conflict else "verified",
        conflict_status="requires_review" if conflict else "none",
    )


def _score_item() -> ScoreItemV1:
    return ScoreItemV1(
        id="score-item-synthetic-001",
        ordinal=1,
        rule_atom_id="rule-atom-synthetic-001",
        metric_id="metric-synthetic-001",
        input_value=Decimal("1.25"),
        input_unit="synthetic_unit",
        evidence_refs=["evidence-synthetic-001"],
        formula_display="Synthetic weighted expression; contract fixture only.",
        expression_snapshot=_expression(),
        formula_source=_formula_source(),
        quote_hash="2" * 64,
        variables=[
            ScoreVariableValueV1(
                name="synthetic_a",
                value=Decimal("1.25"),
                unit="synthetic_unit",
                evidence_refs=["evidence-synthetic-001"],
            ),
            ScoreVariableValueV1(
                name="synthetic_b",
                value=Decimal("2.75"),
                unit="synthetic_unit",
                evidence_refs=["evidence-synthetic-002"],
            ),
        ],
        substitution_expression="synthetic_a*0.25 + synthetic_b*0.75",
        raw_result=Decimal("2.375"),
        rounded_result=Decimal("2.375"),
        deduction=Decimal("0"),
        weight=Decimal("1"),
        rounding=RoundingRuleV1(
            mode="half_up",
            decimal_places=3,
            application_order=1,
        ),
        grade="synthetic-grade",
        status="calculated",
    )


def _score_result() -> ScoreResultV1:
    return ScoreResultV1(
        id="score-result-synthetic-001",
        workflow_run_id="workflow-run-synthetic-001",
        test_run_id="test-run-synthetic-001",
        result_role="candidate",
        score_scope="metric",
        scope_object_id="metric-synthetic-001",
        rule_version_id="rule-version-synthetic-001",
        index_version="knowledge-synthetic-v1",
        calculator_name="synthetic-calculator",
        calculator_version="synthetic-1",
        calculator_profile="synthetic-profile",
        input_hash="3" * 64,
        formula_set_hash="4" * 64,
        base_score=Decimal("2.375"),
        final_score=Decimal("2.375"),
        grade="synthetic-grade",
        calculation_status="calculated",
        officiality="development_candidate",
        limitations=["Synthetic contract fixture; not a business score."],
        created_at=FIXED_TIME,
        score_items=[_score_item()],
    )


def _agent_output() -> AgentOutputV1:
    return AgentOutputV1(
        run_id="agent-run-synthetic-001",
        status="success",
        conclusion=AgentConclusionV1(
            code="score_results_available",
            text="Synthetic candidate explanation backed by result references.",
            subject_refs=["subject-synthetic-001"],
        ),
        findings=[
            AgentFindingV1(
                finding_type="synthetic-finding",
                title="Synthetic candidate finding",
                severity="minor",
                evidence_refs=["evidence-synthetic-001"],
                rule_refs=[
                    AgentRuleReferenceV1(
                        rule_atom_id="rule-atom-synthetic-001",
                        version="SYNTHETIC-1",
                    )
                ],
                confidence=0.5,
                risk="low",
                limitations=["Synthetic fixture only."],
            )
        ],
        formula_refs=[
            AgentFormulaReferenceV1(
                formula_id="formula-synthetic-001",
                version="SYNTHETIC-1",
                formula_hash="9" * 64,
                source_document_id="document-synthetic-formula",
                source_locator={
                    "kind": "document_section",
                    "section": "Synthetic formula contract section",
                    "page": 1,
                },
                source_hash="2" * 64,
            )
        ],
        score_result_refs=["score-result-synthetic-001"],
        needs_human_review=True,
        limitations=["Synthetic contract fixture; no formal fact."],
    )


def _agent_reference_catalog() -> AgentReferenceCatalogV1:
    return AgentReferenceCatalogV1(
        permission_scope_id="scope-synthetic-001",
        requested_scope_refs=["metric-synthetic-001"],
        evidence_records=[
            AgentEvidenceCatalogEntryV1(
                evidence_id="evidence-synthetic-001",
                source_hash="8" * 64,
                permission_scope_id="scope-synthetic-001",
            )
        ],
        rule_records=[
            AgentRuleCatalogEntryV1(
                rule_atom_id="rule-atom-synthetic-001",
                version="SYNTHETIC-1",
                permission_scope_id="scope-synthetic-001",
                applicable_scope_refs=["metric-synthetic-001"],
            )
        ],
        formula_records=[
            AgentFormulaCatalogEntryV1(
                formula_id="formula-synthetic-001",
                version="SYNTHETIC-1",
                formula_hash="9" * 64,
                source_document_id="document-synthetic-formula",
                source_locator={
                    "kind": "document_section",
                    "section": "Synthetic formula contract section",
                    "page": 1,
                },
                source_hash="2" * 64,
                permission_scope_id="scope-synthetic-001",
                applicable_scope_refs=["metric-synthetic-001"],
            )
        ],
        score_result_records=[
            AgentScoreResultCatalogEntryV1(
                score_result_id="score-result-synthetic-001",
                input_hash="3" * 64,
                formula_set_hash="4" * 64,
                permission_scope_id="scope-synthetic-001",
                scope_ref="metric-synthetic-001",
                officiality="development_candidate",
            )
        ],
    )


def _manifest() -> KnowledgeExportManifestV1:
    files = [
        KnowledgeExportFileV1(
            file_id="knowledge-file-synthetic-001",
            path="files/synthetic-rule.md",
            source_uri="https://synthetic.invalid/wiki/source-001",
            source_object_id="source-object-synthetic-001",
            original_title="Synthetic rule source",
            source_version="SYNTHETIC-1",
            export_format="md",
            publication_zone="official_rule",
            notes="",
            sha256="5" * 64,
            size_bytes=128,
            classification="S2",
            permission_scope_id="scope-synthetic-001",
        ),
        KnowledgeExportFileV1(
            file_id="knowledge-file-synthetic-002",
            path="files/synthetic-reference.txt",
            source_uri="https://synthetic.invalid/wiki/source-002",
            original_title="Synthetic reference source",
            source_version="SYNTHETIC-1",
            export_format="txt",
            publication_zone="controlled_reference",
            notes="",
            sha256="6" * 64,
            size_bytes=64,
            classification="S1",
            permission_scope_id="scope-synthetic-002",
        ),
    ]
    return KnowledgeExportManifestV1(
        export_batch_id="knowledge-export-synthetic-001",
        exported_at=FIXED_TIME,
        exported_by="user-synthetic-exporter",
        knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
        items=files,
        integrity=ManifestIntegrityV1(
            file_count=len(files),
            total_size_bytes=sum(item.size_bytes for item in files),
            content_set_hash=calculate_content_set_hash(files),
        ),
    )


def _events() -> list[DomainEventV1]:
    common = {
        "aggregateType": "WorkflowRun",
        "aggregateId": "workflow-run-synthetic-001",
        "actor": {"type": "system", "id": "system-synthetic-001"},
        "correlationId": "correlation-synthetic-001",
    }
    return [
        DomainEventV1.model_validate(
            {
                **common,
                "sequenceNo": 1,
                "eventId": "event-synthetic-001",
                "eventType": "workflow.run.started",
                "occurredAt": "2026-08-06T00:00:00Z",
                "causationId": "command-synthetic-001",
                "payload": {"state": "running"},
            }
        ),
        DomainEventV1.model_validate(
            {
                **common,
                "sequenceNo": 2,
                "eventId": "event-synthetic-002",
                "eventType": "workflow.run.review_required",
                "occurredAt": "2026-08-06T00:00:01Z",
                "causationId": "event-synthetic-001",
                "payload": {"state": "awaiting_review"},
            }
        ),
        DomainEventV1.model_validate(
            {
                **common,
                "sequenceNo": 3,
                "eventId": "event-synthetic-003",
                "eventType": "workflow.run.completed",
                "occurredAt": "2026-08-06T00:00:02Z",
                "causationId": "event-synthetic-002",
                "payload": {"state": "completed"},
            }
        ),
    ]


def render_artifacts() -> dict[str, bytes]:
    conversation = ConversationV1(
        id="conversation-synthetic-001",
        owner_user_id="user-synthetic-001",
        title="Synthetic formal conversation",
        status="active",
        source_channel="web",
        classification="S2",
        permission_scope_id="scope-synthetic-001",
        last_message_at=FIXED_TIME,
        row_version=0,
        created_at=FIXED_TIME,
    )
    message = MessageV1(
        id="message-synthetic-001",
        conversation_id=conversation.id,
        role="assistant",
        message_type="assistant_answer",
        content=AssistantAnswerContentV1(
            markdown="Synthetic answer with controlled references.",
            citation_ids=["citation-synthetic-001"],
            score_result_ids=["score-result-synthetic-001"],
            limitations=["Synthetic contract fixture only."],
        ),
        status="accepted",
        classification="S2",
        permission_scope_id="scope-synthetic-001",
        correlation_id="correlation-synthetic-001",
        created_at=FIXED_TIME,
    )
    parsed_query = ParsedQueryV1(
        agent_key="comparison_insight",
        intent="comparison",
        query="Compare two synthetic result references.",
        entities={"subjectCount": 2},
        knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
        conversation_id=conversation.id,
        page_context={
            "activeRunRef": "run-synthetic-001",
            "selectedSubjectRefs": ["subject-synthetic-a", "subject-synthetic-b"],
        },
    )
    dify_request = DifyChatRequestV1(
        inputs={
            "clientContractVersion": "contracts.v1",
            "pageContextJson": json.dumps(
                {
                    "activeRunRef": "run-synthetic-001",
                    "selectedSubjectRefs": ["subject-synthetic-001"],
                },
                separators=(",", ":"),
                sort_keys=True,
            ),
            "turnRef": "turn-synthetic-001",
        },
        query="Synthetic knowledge question.",
        user="dify-user-synthetic-001",
    )
    citation = Citation(
        knowledge_id="dify:dataset-synthetic:document-synthetic:segment-synthetic",
        title="Synthetic Provider citation",
        source_file="synthetic-document.md",
        source_locator="document_id=document-synthetic; segment_id=segment-synthetic",
        rule_version="SYNTHETIC-1",
        data_status="confirmed",
        source_hash="7" * 64,
        provider_dataset_id="dataset-synthetic",
        provider_document_id="document-synthetic",
        provider_segment_id="segment-synthetic",
    )
    dify_answer = DifyAnswerV1(
        status="success",
        answer="Synthetic Provider answer.",
        citations=[citation],
        knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
        provenance=DifyProviderProvenanceV1(
            provider="SyntheticDify",
            app_id="app-synthetic-001",
            dataset_id="dataset-synthetic",
            conversation_id="provider-conversation-synthetic-001",
            message_id="provider-message-synthetic-001",
        ),
        limitations=["Provider citation is not formal Evidence."],
    )
    insufficient_answer = DifyAnswerV1(
        status="insufficient",
        answer="Synthetic source did not contain enough information.",
        citations=[],
        knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
        provenance=DifyProviderProvenanceV1(
            provider="SyntheticDify",
            app_id="app-synthetic-001",
            dataset_id="dataset-synthetic",
            conversation_id="provider-conversation-synthetic-001",
            message_id="provider-message-synthetic-002",
        ),
        limitations=["Additional synthetic source is required."],
    )
    evidence = EvidenceV1(
        id="evidence-synthetic-001",
        test_run_id="test-run-synthetic-001",
        evidence_type="measurement",
        source_kind="lab_result_cell",
        source_id="file-synthetic-001",
        source_locator=SheetCellLocatorV1(
            sheet="Synthetic Measurements",
            cell_range="B2:C2",
        ),
        excerpt="Synthetic measurement excerpt; no business data.",
        confidence=1,
        source_hash="8" * 64,
        classification="S2",
        permission_scope_id="scope-synthetic-001",
        created_by_type="system",
        created_by_id="system-synthetic-001",
        validation_status="valid",
    )
    unavailable = ScoreResultV1(
        id="score-result-synthetic-unavailable",
        workflow_run_id="workflow-run-synthetic-002",
        test_run_id="test-run-synthetic-002",
        result_role="candidate",
        score_scope="metric",
        scope_object_id="metric-synthetic-002",
        calculation_status="score_unavailable",
        officiality="development_candidate",
        limitations=["Synthetic input is intentionally unavailable."],
        created_at=FIXED_TIME,
        score_items=[],
    )
    manifest = _manifest()
    invalid_conversation = conversation.model_dump(mode="json", by_alias=True)
    invalid_conversation["status"] = "archived"
    invalid_query = parsed_query.model_dump(mode="json", by_alias=True)
    invalid_query["agentKey"] = "unknown_agent"
    invalid_dify = dify_answer.model_dump(mode="json", by_alias=True)
    invalid_dify["provenance"]["datasetId"] = "dataset-other"
    invalid_evidence = evidence.model_dump(mode="json", by_alias=True)
    invalid_evidence["sourceLocator"] = {
        "kind": "time_range",
        "startMs": 0,
        "endMs": 1,
    }
    invalid_score = _score_result().model_dump(mode="json", by_alias=True)
    invalid_score["inputHash"] = None
    invalid_agent = _agent_output().model_dump(mode="json", by_alias=True)
    invalid_agent["findings"][0]["evidenceRefs"] = ["evidence-missing-001"]
    invalid_manifest_hash = manifest.model_dump(mode="json", by_alias=True)
    invalid_manifest_hash["integrity"]["contentSetHash"] = "0" * 64
    invalid_manifest_scope = manifest.model_dump(mode="json", by_alias=True)
    invalid_manifest_scope["items"][0]["classification"] = "S5"
    invalid_manifest_scope["items"][0]["permissionScopeId"] = ""
    events = _events()
    artifacts = {
        "conversation.valid.json": _model_json(conversation),
        "conversation.invalid.json": _json(invalid_conversation),
        "message.valid.json": _model_json(message),
        "parsed-query.valid.json": _model_json(parsed_query),
        "parsed-query.invalid.json": _json(invalid_query),
        "dify-chat-request.valid.json": _json(dify_request.to_provider_payload()),
        "dify-answer.success.json": _model_json(dify_answer),
        "dify-answer.insufficient.json": _model_json(insufficient_answer),
        "dify-answer.invalid-provenance.json": _json(invalid_dify),
        "evidence.valid.json": _model_json(evidence),
        "evidence.invalid-locator.json": _json(invalid_evidence),
        "formula-definition.synthetic.valid.json": _model_json(_formula()),
        "formula-definition.synthetic.conflict.json": _model_json(
            _formula(conflict=True)
        ),
        "score-result.calculated-candidate.valid.json": _model_json(_score_result()),
        "score-result.unavailable.valid.json": _model_json(unavailable),
        "score-result.invalid-missing-provenance.json": _json(invalid_score),
        "agent-output.valid.json": _model_json(_agent_output()),
        "agent-reference-catalog.valid.json": _model_json(
            _agent_reference_catalog()
        ),
        "agent-output.invalid-reference.json": _json(invalid_agent),
        "knowledge-export-manifest.valid.json": _model_json(manifest),
        "knowledge-export-manifest.invalid-hash.json": _json(invalid_manifest_hash),
        "knowledge-export-manifest.invalid-classification-permission.json": _json(
            invalid_manifest_scope
        ),
        "workflow-events.jsonl": b"".join(
            _json_line(event.model_dump(mode="json", by_alias=True)) for event in events
        ),
    }
    for name, model in SCHEMA_MODELS.items():
        artifacts[f"schema/{name}.schema.json"] = _json(
            model.model_json_schema(mode="validation", by_alias=True)
        )
    return artifacts


def write_artifacts(output: Path) -> None:
    artifacts = render_artifacts()
    for relative_path, content in artifacts.items():
        destination = output / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    write_artifacts(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

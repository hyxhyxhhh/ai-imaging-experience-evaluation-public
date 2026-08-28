"""Formal contracts v1 validators, layering, and synthetic fixture gates."""

import json
from pathlib import Path
from typing import cast

import pytest
from pydantic import BaseModel, ValidationError

from contracts.domain_v1.agent import (
    AgentEvidenceCatalogEntryV1,
    AgentFormulaCatalogEntryV1,
    AgentOutputV1,
    AgentReferenceCatalogV1,
    AgentRuleCatalogEntryV1,
    AgentScoreResultCatalogEntryV1,
    validate_agent_output_references,
)
from contracts.domain_v1.conversation import ConversationV1, MessageV1
from contracts.domain_v1.dify import DifyAnswerV1, DifyChatRequestV1
from contracts.domain_v1.enums import (
    Classification,
    ComparabilityStatus,
    ComparisonRole,
    ComparisonType,
    DataQualityStatus,
    IssueEvidenceLinkStatus,
    MeasurementValidity,
    NormalizationStatus,
    PublicationZone,
    ReportStatus,
    ReviewDecision,
    RiskLevel,
    ScenarioStage,
    Severity,
    TemplateValidationStatus,
)
from contracts.domain_v1.events import DomainEventV1, validate_event_sequence
from contracts.domain_v1.evidence import EvidenceV1
from contracts.domain_v1.knowledge import (
    KnowledgeExportFileV1,
    KnowledgeExportManifestV1,
)
from contracts.domain_v1.routing import (
    AgentCapability,
    AgentRouteV1,
    AgentRoutingDecisionV1,
    ParsedQueryV1,
    map_demo_intent,
)
from contracts.domain_v1.scoring import FormulaDefinitionV1, ScoreResultV1
from contracts.models import AgentKey, Citation, Intent
from contracts.orchestration import QueryIntent

FIXTURE_ROOT = Path("tests/fixtures/contracts/v1")


def _load(name: str) -> object:
    return json.loads((FIXTURE_ROOT / name).read_text(encoding="utf-8"))


VALID_FIXTURES: list[tuple[str, type[BaseModel]]] = [
    ("conversation.valid.json", ConversationV1),
    ("message.valid.json", MessageV1),
    ("parsed-query.valid.json", ParsedQueryV1),
    ("dify-chat-request.valid.json", DifyChatRequestV1),
    ("dify-answer.success.json", DifyAnswerV1),
    ("dify-answer.insufficient.json", DifyAnswerV1),
    ("evidence.valid.json", EvidenceV1),
    ("formula-definition.synthetic.valid.json", FormulaDefinitionV1),
    ("formula-definition.synthetic.conflict.json", FormulaDefinitionV1),
    ("score-result.calculated-candidate.valid.json", ScoreResultV1),
    ("score-result.unavailable.valid.json", ScoreResultV1),
    ("agent-output.valid.json", AgentOutputV1),
    ("agent-reference-catalog.valid.json", AgentReferenceCatalogV1),
    ("knowledge-export-manifest.valid.json", KnowledgeExportManifestV1),
]


@pytest.mark.parametrize(("name", "model"), VALID_FIXTURES)
def test_valid_synthetic_fixtures_parse(name: str, model: type[BaseModel]) -> None:
    parsed = model.model_validate(_load(name))
    if isinstance(parsed, DifyChatRequestV1):
        assert "schemaVersion" not in parsed.to_provider_payload()
    else:
        assert parsed.model_dump(mode="json", by_alias=True)["schemaVersion"].endswith(
            ".v1"
        )


def test_dify_request_provider_payload_matches_the_public_transport_contract() -> None:
    request = DifyChatRequestV1.model_validate(_load("dify-chat-request.valid.json"))
    assert request.to_provider_payload() == {
        "inputs": {
            "clientContractVersion": "contracts.v1",
            "pageContextJson": (
                '{"activeRunRef":"run-synthetic-001",'
                '"schemaVersion":"page-context.v1",'
                '"selectedComparisonRef":null,'
                '"selectedScoreResultRef":null,'
                '"selectedSubjectRefs":["subject-synthetic-001"],'
                '"selectedView":null}'
            ),
            "turnRef": "turn-synthetic-001",
        },
        "query": "Synthetic knowledge question.",
        "responseMode": "streaming",
        "user": "dify-user-synthetic-001",
        "autoGenerateName": False,
    }


def test_dify_contract_rejects_unlisted_inputs_and_private_provider_content() -> None:
    request = cast(dict[str, object], _load("dify-chat-request.valid.json"))
    with pytest.raises(ValidationError):
        DifyChatRequestV1.model_validate(
            {**request, "inputs": {"workbookBody": "private synthetic body"}}
        )

    answer = cast(dict[str, object], _load("dify-answer.success.json"))
    with pytest.raises(ValidationError, match="private reasoning"):
        DifyAnswerV1.model_validate(
            {**answer, "answer": "<think>private reasoning</think>Public answer"}
        )
    with pytest.raises(ValidationError):
        DifyAnswerV1.model_validate(
            {**answer, "providerRawOutput": {"event": "agent_thought"}}
        )


def test_dify_embedded_page_context_is_validated_and_canonicalized() -> None:
    request = cast(dict[str, object], _load("dify-chat-request.valid.json"))
    inputs = {
        "clientContractVersion": "contracts.v1",
        "pageContextJson": json.dumps(
            {
                "selectedView": "score_overview",
                "activeRunRef": "run-synthetic-001",
            }
        ),
        "turnRef": "turn-synthetic-001",
    }
    parsed = DifyChatRequestV1.model_validate({**request, "inputs": inputs})
    canonical = parsed.to_provider_payload()["inputs"]
    assert isinstance(canonical, dict)
    context_json = canonical["pageContextJson"]
    assert isinstance(context_json, str)
    assert json.loads(context_json) == {
        "activeRunRef": "run-synthetic-001",
        "schemaVersion": "page-context.v1",
        "selectedComparisonRef": None,
        "selectedScoreResultRef": None,
        "selectedSubjectRefs": [],
        "selectedView": "score_overview",
    }
    assert context_json == json.dumps(
        json.loads(context_json),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )

    for invalid_context in (
        {"providerRawOutput": {"event": "agent_thought"}},
        {"activeRunRef": "run-synthetic-001", "workbookBody": "private"},
        ["run-synthetic-001"],
    ):
        with pytest.raises(ValidationError, match="ControlledPageContext"):
            DifyChatRequestV1.model_validate(
                {
                    **request,
                    "inputs": {
                        **inputs,
                        "pageContextJson": json.dumps(invalid_context),
                    },
                }
            )


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("conversation.invalid.json", ConversationV1),
        ("parsed-query.invalid.json", ParsedQueryV1),
        ("dify-answer.invalid-provenance.json", DifyAnswerV1),
        ("evidence.invalid-locator.json", EvidenceV1),
        ("score-result.invalid-missing-provenance.json", ScoreResultV1),
        ("knowledge-export-manifest.invalid-hash.json", KnowledgeExportManifestV1),
        (
            "knowledge-export-manifest.invalid-classification-permission.json",
            KnowledgeExportManifestV1,
        ),
    ],
)
def test_invalid_synthetic_fixtures_are_rejected(
    name: str, model: type[BaseModel]
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(_load(name))


def test_core_enum_values_match_the_formal_design() -> None:
    expected: dict[type[object], set[str]] = {
        Classification: {"S1", "S2", "S3", "S4"},
        ScenarioStage: {"pre_capture", "capture"},
        PublicationZone: {
            "official_rule",
            "controlled_reference",
            "case_evidence",
            "candidate_quarantine",
            "evaluation_gold",
        },
        MeasurementValidity: {
            "valid",
            "invalid",
            "missing",
            "disputed",
            "not_applicable",
        },
        DataQualityStatus: {"pass", "warn", "block"},
        RiskLevel: {"low", "medium", "high"},
        Severity: {"blocker", "critical", "major", "minor", "info"},
        ReviewDecision: {"accepted", "corrected", "rejected", "insufficient_data"},
        ReportStatus: {
            "draft",
            "pending_review",
            "returned",
            "approved",
            "published",
            "revoked",
            "archived",
            "void",
        },
        ComparisonType: {"vertical_version", "horizontal_competitor", "mixed"},
        ComparisonRole: {"baseline", "candidate", "competitor"},
        ComparabilityStatus: {"pass", "warn", "fail", "not_available"},
        NormalizationStatus: {"not_required", "calculated", "unavailable", "invalidated"},
        IssueEvidenceLinkStatus: {"candidate", "confirmed", "rejected", "revoked"},
        TemplateValidationStatus: {"draft", "valid", "approved", "invalid", "retired"},
    }
    for enum_type, values in expected.items():
        assert {str(item) for item in cast(type[Classification], enum_type)} == values


def test_agent_keys_are_extended_without_breaking_basic_qa() -> None:
    assert {item.value for item in AgentKey} == {
        "basic_qa",
        "kei_explain",
        "comparison_insight",
        "jira_analysis",
        "report_draft",
    }
    assert AgentKey("basic_qa") is AgentKey.BASIC_QA
    assert map_demo_intent(Intent.KNOWLEDGE_QUESTION) is QueryIntent.GENERAL_QA
    assert map_demo_intent(Intent.RULE_QUESTION) is QueryIntent.RULE_QUERY
    with pytest.raises(ValueError):
        AgentKey("unknown_agent")


def test_formal_message_rejects_role_mismatch_extra_and_naive_time() -> None:
    payload = cast(dict[str, object], _load("message.valid.json"))
    with pytest.raises(ValidationError, match="must match"):
        MessageV1.model_validate({**payload, "role": "user"})
    with pytest.raises(ValidationError):
        MessageV1.model_validate({**payload, "providerRawOutput": {"private": True}})
    with pytest.raises(ValidationError, match="timezone"):
        MessageV1.model_validate({**payload, "createdAt": "2026-08-06T00:00:00"})


def test_dify_citation_is_not_formal_evidence() -> None:
    answer = DifyAnswerV1.model_validate(_load("dify-answer.success.json"))
    provider_citation = answer.citations[0]
    assert isinstance(provider_citation, Citation)
    with pytest.raises(ValidationError):
        EvidenceV1.model_validate(
            provider_citation.model_dump(mode="json", by_alias=True)
        )


def test_dify_answer_status_citation_and_dataset_matrix_is_enforced() -> None:
    success = cast(dict[str, object], _load("dify-answer.success.json"))
    unverified = json.loads(json.dumps(success))
    unverified["citations"][0]["dataStatus"] = "unverified"
    unverified["citations"][0]["ruleVersion"] = None
    with pytest.raises(ValidationError, match="success requires confirmed"):
        DifyAnswerV1.model_validate(unverified)

    missing_dataset = json.loads(json.dumps(success))
    missing_dataset["provenance"]["datasetId"] = None
    with pytest.raises(ValidationError, match="requires Dataset"):
        DifyAnswerV1.model_validate(missing_dataset)

    unverified["status"] = "unverified"
    assert DifyAnswerV1.model_validate(unverified).status.value == "unverified"


def test_route_requires_capabilities_for_intent_and_all_demo_intents_execute() -> None:
    demo_routes = {
        Intent.KNOWLEDGE_QUESTION: [AgentCapability.KNOWLEDGE_SEARCH],
        Intent.RULE_QUESTION: [
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.RULE_EXPLAIN,
        ],
        Intent.PROGRESS_QUESTION: [AgentCapability.RUN_STATUS_READ],
        Intent.UNSUPPORTED: [AgentCapability.KNOWLEDGE_SEARCH],
    }
    for demo_intent, capabilities in demo_routes.items():
        query = ParsedQueryV1(
            agent_key="basic_qa",
            intent=map_demo_intent(demo_intent),
            query="Synthetic routed question.",
            knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
            conversation_id="conversation-synthetic-001",
        )
        route = AgentRouteV1(
            agent_key="basic_qa",
            target_type="dify_app",
            target_ref="dify-app-synthetic-001",
            capabilities=capabilities,
        )
        AgentRoutingDecisionV1(parsed_query=query, route=route)

    score_query = ParsedQueryV1(
        agent_key="kei_explain",
        intent="score_explain",
        query="Explain a synthetic score reference.",
        knowledge_version="SYNTHETIC-KNOWLEDGE-V1",
        conversation_id="conversation-synthetic-001",
    )
    incomplete_route = AgentRouteV1(
        agent_key="kei_explain",
        target_type="business_service",
        target_ref="score-service-synthetic-001",
        capabilities=[AgentCapability.KNOWLEDGE_SEARCH],
    )
    with pytest.raises(ValidationError, match="do not satisfy"):
        AgentRoutingDecisionV1(parsed_query=score_query, route=incomplete_route)


def test_score_unavailable_and_formal_assignment_are_hard_rejected() -> None:
    unavailable = cast(dict[str, object], _load("score-result.unavailable.valid.json"))
    with pytest.raises(ValidationError, match="cannot carry numeric"):
        ScoreResultV1.model_validate({**unavailable, "finalScore": "1"})
    calculated = cast(
        dict[str, object], _load("score-result.calculated-candidate.valid.json")
    )
    with pytest.raises(ValidationError, match="future approved authorization"):
        ScoreResultV1.model_validate({**calculated, "officiality": "formal"})


def test_agent_output_references_require_server_catalog() -> None:
    output = AgentOutputV1.model_validate(_load("agent-output.valid.json"))
    catalog = AgentReferenceCatalogV1(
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
    validate_agent_output_references(output, catalog)

    wrong_version_payload = json.loads(json.dumps(_load("agent-output.valid.json")))
    wrong_version_payload["findings"][0]["ruleRefs"][0]["version"] = "FORGED-2"
    wrong_version = AgentOutputV1.model_validate(wrong_version_payload)
    with pytest.raises(ValueError, match="RuleAtom version"):
        validate_agent_output_references(wrong_version, catalog)

    wrong_formula_payload = json.loads(
        json.dumps(_load("agent-output.valid.json"))
    )
    wrong_formula_payload["formulaRefs"][0]["version"] = "FORGED-2"
    wrong_formula = AgentOutputV1.model_validate(wrong_formula_payload)
    with pytest.raises(ValueError, match="FormulaDefinition provenance"):
        validate_agent_output_references(wrong_formula, catalog)

    invalid = AgentOutputV1.model_validate(_load("agent-output.invalid-reference.json"))
    with pytest.raises(ValueError, match="unknown Evidence"):
        validate_agent_output_references(invalid, catalog)


def test_agent_catalog_rejects_permission_scope_and_unchecked_hashes() -> None:
    with pytest.raises(ValidationError, match="permission scope"):
        AgentReferenceCatalogV1(
            permission_scope_id="scope-synthetic-001",
            requested_scope_refs=["metric-synthetic-001"],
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
                    permission_scope_id="scope-other",
                    applicable_scope_refs=["metric-synthetic-001"],
                )
            ],
        )
    with pytest.raises(ValidationError, match="not applicable"):
        AgentReferenceCatalogV1(
            permission_scope_id="scope-synthetic-001",
            requested_scope_refs=["metric-synthetic-001"],
            rule_records=[
                AgentRuleCatalogEntryV1(
                    rule_atom_id="rule-atom-synthetic-001",
                    version="SYNTHETIC-1",
                    permission_scope_id="scope-synthetic-001",
                    applicable_scope_refs=["metric-other"],
                )
            ],
        )
    with pytest.raises(ValidationError):
        AgentScoreResultCatalogEntryV1.model_validate(
            {
                "scoreResultId": "score-result-synthetic-001",
                "inputHash": "3" * 64,
                "formulaSetHash": "4" * 64,
                "permissionScopeId": "scope-synthetic-001",
                "scopeRef": "metric-synthetic-001",
                "officiality": "development_candidate",
                "hashValidated": False,
            }
        )


def test_agent_conclusion_is_candidate_text_and_status_matrix_is_consistent() -> None:
    schema = AgentOutputV1.model_json_schema(mode="validation", by_alias=True)
    conclusion = schema["$defs"]["AgentConclusionV1"]
    assert set(conclusion["properties"]) == {"code", "text", "subjectRefs"}
    payload = cast(dict[str, object], _load("agent-output.valid.json"))
    with pytest.raises(ValidationError, match="inconsistent"):
        AgentOutputV1.model_validate(
            {
                **payload,
                "conclusion": {
                    "code": "evidence_insufficient",
                    "text": "Synthetic evidence is insufficient.",
                },
            }
        )
    failed = json.loads(json.dumps(payload))
    failed["status"] = "failed"
    failed["conclusion"] = {
        "code": "processing_failed",
        "text": "Synthetic processing failed.",
    }
    with pytest.raises(ValidationError, match="cannot carry business results"):
        AgentOutputV1.model_validate(failed)


def test_agent_finding_schema_requires_nonempty_evidence_and_rule_refs() -> None:
    runtime_schema = AgentOutputV1.model_json_schema(mode="validation", by_alias=True)
    tracked_schema = _load("schema/agent-output.schema.json")
    assert tracked_schema == runtime_schema

    definitions = runtime_schema.get("$defs")
    assert isinstance(definitions, dict)
    finding = definitions.get("AgentFindingV1")
    assert isinstance(finding, dict)
    required = finding.get("required")
    properties = finding.get("properties")
    assert isinstance(required, list)
    assert isinstance(properties, dict)
    assert {"evidenceRefs", "ruleRefs"}.issubset(required)
    for field_name in ("evidenceRefs", "ruleRefs"):
        field_schema = properties.get(field_name)
        assert isinstance(field_schema, dict)
        assert field_schema.get("minItems") == 1
        assert "default" not in field_schema


def test_agent_output_enforces_positive_reference_completeness() -> None:
    payload = json.loads(json.dumps(_load("agent-output.valid.json")))

    conflict_without_findings = json.loads(json.dumps(payload))
    conflict_without_findings.update(
        {
            "status": "conflict",
            "conclusion": {
                "code": "conflict_requires_review",
                "text": "Synthetic conflict requires review.",
            },
            "findings": [],
            "formulaRefs": [],
            "scoreResultRefs": [],
        }
    )
    with pytest.raises(ValidationError, match="requires referenced findings"):
        AgentOutputV1.model_validate(conflict_without_findings)

    analysis_without_findings = json.loads(json.dumps(payload))
    analysis_without_findings.update(
        {
            "conclusion": {
                "code": "analysis_completed",
                "text": "Synthetic analysis completed.",
            },
            "findings": [],
            "formulaRefs": [],
            "scoreResultRefs": [],
            "needsHumanReview": False,
        }
    )
    with pytest.raises(ValidationError, match="requires referenced findings"):
        AgentOutputV1.model_validate(analysis_without_findings)

    score_without_formula = json.loads(json.dumps(payload))
    score_without_formula["formulaRefs"] = []
    with pytest.raises(ValidationError, match="requires formulaRefs"):
        AgentOutputV1.model_validate(score_without_formula)


def test_agent_output_rejects_finding_without_evidence_even_without_review() -> None:
    payload = json.loads(json.dumps(_load("agent-output.valid.json")))
    payload["findings"][0]["evidenceRefs"] = []
    payload["findings"][0]["confidence"] = 0.9
    payload["needsHumanReview"] = False
    with pytest.raises(ValidationError, match="evidenceRefs"):
        AgentOutputV1.model_validate(payload)


def test_agent_output_rejects_finding_without_rule_even_with_review() -> None:
    payload = json.loads(json.dumps(_load("agent-output.valid.json")))
    payload["findings"][0]["ruleRefs"] = []
    payload["needsHumanReview"] = True
    with pytest.raises(ValidationError, match="ruleRefs"):
        AgentOutputV1.model_validate(payload)


@pytest.mark.parametrize(
    ("confidence", "risk", "rule_refs"),
    [
        (0.79, "low", [{"ruleAtomId": "rule-atom-synthetic-001", "version": "SYNTHETIC-1"}]),
        (0.9, "high", [{"ruleAtomId": "rule-atom-synthetic-001", "version": "SYNTHETIC-1"}]),
    ],
)
def test_agent_output_enforces_mandatory_human_review(
    confidence: float,
    risk: str,
    rule_refs: list[dict[str, str]],
) -> None:
    payload = json.loads(json.dumps(_load("agent-output.valid.json")))
    payload["findings"][0].update(
        {
            "confidence": confidence,
            "risk": risk,
            "ruleRefs": rule_refs,
        }
    )
    payload["needsHumanReview"] = False
    with pytest.raises(ValidationError, match="require human review"):
        AgentOutputV1.model_validate(payload)


def test_agent_output_allows_review_false_only_when_no_mandatory_gate_matches() -> None:
    payload = json.loads(json.dumps(_load("agent-output.valid.json")))
    payload["findings"][0].update({"confidence": 0.8, "risk": "low"})
    payload["needsHumanReview"] = False
    AgentOutputV1.model_validate(payload)


def test_manifest_lineage_and_canonical_paths_are_required() -> None:
    payload = json.loads(json.dumps(_load("knowledge-export-manifest.valid.json")))
    parsed = KnowledgeExportManifestV1.model_validate(payload)
    assert parsed.exported_by == "user-synthetic-exporter"
    assert parsed.items[0].original_title == "Synthetic rule source"
    for invalid_path in (
        "C:/Users/synthetic/source.md",
        "files/./source.md",
        "files//source.md",
        "files/source.md/",
    ):
        invalid = json.loads(json.dumps(payload))
        invalid["items"][0]["path"] = invalid_path
        with pytest.raises(ValidationError, match="path"):
            KnowledgeExportManifestV1.model_validate(invalid)


def test_manifest_source_uri_uses_only_approved_non_local_schemes() -> None:
    payload = json.loads(json.dumps(_load("knowledge-export-manifest.valid.json")))
    item = payload["items"][0]
    storage_item = {**item, "sourceUri": "storage://synthetic-bucket/source/rule.md"}
    parsed = KnowledgeExportFileV1.model_validate(storage_item)
    assert str(parsed.source_uri) == "storage://synthetic-bucket/source/rule.md"

    local_path = "C:" + "/Users/" + "synthetic/private.md"
    for invalid_uri in (
        "file:///" + local_path,
        "https://user:secret@synthetic.invalid/source.md",
        "storage://synthetic-bucket/" + local_path,
        "https://synthetic.invalid/%2FUsers/synthetic/private.md",
        "https://synthetic.invalid/source.md?access_token=synthetic-secret",
        "https://synthetic.invalid/source.md#token=synthetic-secret",
    ):
        with pytest.raises(ValidationError, match=r"sourceUri|URL scheme"):
            KnowledgeExportFileV1.model_validate({**item, "sourceUri": invalid_uri})


def test_expression_hash_self_supersedes_utc_and_private_reasoning_are_guarded() -> None:
    formula = json.loads(
        json.dumps(_load("formula-definition.synthetic.valid.json"))
    )
    formula["expressionSnapshot"]["expression"] = "tampered_expression()"
    with pytest.raises(ValidationError, match="expressionHash"):
        FormulaDefinitionV1.model_validate(formula)

    score = cast(
        dict[str, object], _load("score-result.calculated-candidate.valid.json")
    )
    score["supersedesId"] = score["id"]
    with pytest.raises(ValidationError, match="supersede itself"):
        ScoreResultV1.model_validate(score)

    conversation = cast(dict[str, object], _load("conversation.valid.json"))
    conversation["createdAt"] = "2026-08-06T08:00:00+08:00"
    normalized = ConversationV1.model_validate(conversation)
    assert normalized.created_at.isoformat() == "2026-08-06T00:00:00+00:00"

    message = json.loads(json.dumps(_load("message.valid.json")))
    message["content"]["markdown"] = "<think>private</think>Public"
    with pytest.raises(ValidationError, match="private reasoning"):
        MessageV1.model_validate(message)

    business_event = json.loads(json.dumps(_load("message.valid.json")))
    business_event.update(
        {"role": "business_event", "messageType": "business_event"}
    )
    business_event["content"] = {
        "kind": "business_event",
        "eventType": "workflow.node_completed",
        "summary": "<think>private reasoning</think>Public event summary",
        "resourceRefs": [],
    }
    with pytest.raises(ValidationError, match="private reasoning"):
        MessageV1.model_validate(business_event)


def test_domain_event_uses_nested_actor_envelope() -> None:
    line = (FIXTURE_ROOT / "workflow-events.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()[0]
    payload = json.loads(line)
    assert payload["actor"] == {"type": "system", "id": "system-synthetic-001"}
    legacy = {**payload, "actorType": "system", "actorId": "system-synthetic-001"}
    legacy.pop("actor")
    with pytest.raises(ValidationError):
        DomainEventV1.model_validate(legacy)


def test_workflow_event_fixture_has_valid_order_and_causation() -> None:
    events = [
        DomainEventV1.model_validate(json.loads(line))
        for line in (FIXTURE_ROOT / "workflow-events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    validate_event_sequence(events)
    tampered = events[1].model_copy(update={"causation_id": "event-unrelated"})
    with pytest.raises(ValueError, match="causationId"):
        validate_event_sequence([events[0], tampered, events[2]])

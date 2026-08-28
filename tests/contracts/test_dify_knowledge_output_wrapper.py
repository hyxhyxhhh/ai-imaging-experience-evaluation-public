"""Executable contracts for Dify node 12 and node 80."""

import json
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from contracts.orchestration import DifyFormalAnswerEnvelope
from imaging_domain.meta_help import META_HELP_ANSWER

ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_WRAPPER = ROOT / "docs" / "dify" / "code" / "task005c_knowledge_output_wrapper.py"
CLARIFICATION_WRAPPER = ROOT / "docs" / "dify" / "code" / "task005c_clarification_or_meta_help.py"


def _knowledge_wrapper() -> Callable[..., dict[str, str]]:
    return cast(
        Callable[..., dict[str, str]],
        runpy.run_path(str(KNOWLEDGE_WRAPPER))["main"],
    )


def _clarification_wrapper() -> Callable[[str, str, str], dict[str, str]]:
    return cast(
        Callable[[str, str, str], dict[str, str]],
        runpy.run_path(str(CLARIFICATION_WRAPPER))["main"],
    )


@pytest.mark.parametrize(
    ("intent", "expected_view"),
    [("general_qa", "text"), ("rule_query", "rule_answer")],
)
def test_node12_maps_success_ui_view_deterministically(intent: str, expected_view: str) -> None:
    answer = json.dumps(
        {"knowledgeStatus": "supported", "publicAnswer": "受控知识回答"},
        ensure_ascii=False,
    )
    result = _knowledge_wrapper()(answer, [{"segment": "synthetic"}], "turn-p0-001", intent)

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.intent.value == intent
    assert envelope.assistant_payload.status.value == "ok"
    assert envelope.assistant_payload.ui_view.value == expected_view
    assert envelope.assistant_payload.result_ref is None


@pytest.mark.parametrize("intent", ["general_qa", "rule_query"])
def test_node12_insufficient_always_uses_text(intent: str) -> None:
    result = _knowledge_wrapper()(
        json.dumps({"knowledgeStatus": "insufficient", "publicAnswer": "受控终态"}),
        [],
        "turn-p0-002",
        intent,
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.status.value == "insufficient"
    assert envelope.assistant_payload.ui_view.value == "text"


@pytest.mark.parametrize(
    ("knowledge_status", "expected_status"),
    [
        ("supported", "ok"),
        ("insufficient", "insufficient"),
        ("conflict", "insufficient"),
    ],
)
def test_node12_accepts_strict_tagged_private_handoff(
    knowledge_status: str,
    expected_status: str,
) -> None:
    answer = (
        f"[KNOWLEDGE_STATUS]{knowledge_status}[/KNOWLEDGE_STATUS]\n"
        "[PUBLIC_ANSWER]\n受控分层回答\n[/PUBLIC_ANSWER]"
    )

    result = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-tagged")],
        "turn-tagged-001",
        "general_qa",
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.status.value == expected_status
    if knowledge_status == "conflict":
        assert envelope.public_answer == "当前检索依据不足以确认资料冲突，暂不形成唯一结论。"
    else:
        assert envelope.public_answer == "受控分层回答"


@pytest.mark.parametrize("knowledge_status", ["supported", "insufficient", "conflict"])
def test_node12_accepts_minimal_single_header_handoff(
    knowledge_status: str,
) -> None:
    answer = f"[KNOWLEDGE_HANDOFF_V1:{knowledge_status}]\n受控分层回答"

    result = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-minimal")],
        "turn-handoff-v1",
        "general_qa",
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    expected_status = (
        "insufficient"
        if knowledge_status == "conflict"
        else ("ok" if knowledge_status == "supported" else "insufficient")
    )
    assert envelope.assistant_payload.status.value == expected_status
    if knowledge_status == "conflict":
        assert envelope.public_answer == "当前检索依据不足以确认资料冲突，暂不形成唯一结论。"
    else:
        assert envelope.public_answer == "受控分层回答"


def test_node12_minimal_handoff_is_deterministic_for_ten_repeated_runs() -> None:
    answer = "[KNOWLEDGE_HANDOFF_V1:supported]\n受控分层回答"
    results = [
        _knowledge_wrapper()(
            answer,
            [_citation_resource("segment-repeat")],
            "turn-repeat-001",
            "general_qa",
        )
        for _ in range(10)
    ]

    assert all(result == results[0] for result in results)
    envelope = DifyFormalAnswerEnvelope.model_validate_json(results[0]["result"])
    assert envelope.assistant_payload.status.value == "ok"
    assert envelope.public_answer == "受控分层回答"


@pytest.mark.parametrize("knowledge_status", ["supported", "insufficient", "conflict"])
def test_node12_accepts_eof_terminated_private_handoff(
    knowledge_status: str,
) -> None:
    answer = (
        f"[KNOWLEDGE_STATUS]{knowledge_status}[/KNOWLEDGE_STATUS]\n[PUBLIC_ANSWER]\n受控分层回答"
    )

    result = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-eof")],
        "turn-tagged-eof",
        "general_qa",
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    expected_status = (
        "insufficient"
        if knowledge_status == "conflict"
        else ("ok" if knowledge_status == "supported" else "insufficient")
    )
    assert envelope.assistant_payload.status.value == expected_status
    if knowledge_status == "conflict":
        assert envelope.public_answer == "当前检索依据不足以确认资料冲突，暂不形成唯一结论。"
    else:
        assert envelope.public_answer == "受控分层回答"


@pytest.mark.parametrize(
    "answer",
    [
        "<think>未闭合私有推理\n[KNOWLEDGE_HANDOFF_V1:supported]\n回答",
        "前言\n[KNOWLEDGE_HANDOFF_V1:supported]\n回答",
        "[KNOWLEDGE_HANDOFF_V1:unknown]\n回答",
        "[KNOWLEDGE_HANDOFF_V1:supported]回答",
        "[KNOWLEDGE_HANDOFF_V1:supported]\n回答内含[KNOWLEDGE_HANDOFF_V1:保留标记",
        "[KNOWLEDGE_STATUS]supported[/KNOWLEDGE_STATUS]\n缺少公开回答开始标记",
        (
            "[KNOWLEDGE_STATUS]supported[/KNOWLEDGE_STATUS]\n"
            "[PUBLIC_ANSWER]\n包含[/PUBLIC_ANSWER]保留标记\n[/PUBLIC_ANSWER]"
        ),
        "supported\n受控分层回答",
    ],
)
def test_node12_tagged_private_handoff_still_fails_closed(answer: str) -> None:
    result = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-malformed")],
        "turn-tagged-invalid",
        "general_qa",
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.status.value == "failed"
    assert envelope.public_answer == "知识解释输出未通过正式契约校验，请稍后重试。"


def _citation_resource(segment_id: str) -> dict[str, object]:
    return {
        "content": "受控证据",
        "metadata": {
            "dataset_id": "dataset-approved",
            "document_id": "document-approved",
            "segment_id": segment_id,
        },
    }


@pytest.mark.parametrize("intent", ["general_qa", "rule_query"])
def test_node12_conflict_requires_two_distinct_formal_evidence_refs(intent: str) -> None:
    answer = json.dumps({"knowledgeStatus": "conflict", "publicAnswer": "正式资料存在冲突"})

    insufficient = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-a"), _citation_resource("segment-a")],
        "turn-conflict-insufficient",
        intent,
    )
    conflict = _knowledge_wrapper()(
        answer,
        [_citation_resource("segment-a"), _citation_resource("segment-b")],
        "turn-conflict-supported",
        intent,
    )

    insufficient_envelope = DifyFormalAnswerEnvelope.model_validate_json(insufficient["result"])
    conflict_envelope = DifyFormalAnswerEnvelope.model_validate_json(conflict["result"])
    assert insufficient_envelope.assistant_payload.status.value == "insufficient"
    assert conflict_envelope.assistant_payload.status.value == "conflict"
    assert conflict_envelope.assistant_payload.ui_view.value == "text"


def test_node12_rejects_nonknowledge_intent() -> None:
    with pytest.raises(ValueError, match="intent invalid"):
        _knowledge_wrapper()(
            json.dumps({"knowledgeStatus": "supported", "publicAnswer": "回答"}),
            [{}],
            "turn-p0-003",
            "score_overview",
        )


@pytest.mark.parametrize("knowledge_status", ["supported", "insufficient", "conflict"])
def test_node12_forces_unverified_target_stage_to_deterministic_insufficient(
    knowledge_status: str,
) -> None:
    answer = json.dumps(
        {"knowledgeStatus": knowledge_status, "publicAnswer": "错误地迁移了相邻阶段标准。"},
        ensure_ascii=False,
    )

    result = _knowledge_wrapper()(
        answer,
        [{"segment": "仅有拍前证据"}],
        "turn-stage-gate-001",
        "general_qa",
        "target_unverified",
    )

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.status.value == "insufficient"
    assert envelope.assistant_payload.ui_view.value == "text"
    assert "目标范围" in envelope.public_answer
    assert "错误地迁移" not in envelope.public_answer


def test_node80_meta_help_is_fixed_formal_answer_without_evidence() -> None:
    first = _clarification_wrapper()("turn-p0-meta-001", "general_qa", "[]")
    second = _clarification_wrapper()("turn-p0-meta-001", "general_qa", "[]")

    assert first == second
    envelope = DifyFormalAnswerEnvelope.model_validate_json(first["result"])
    assert envelope.assistant_payload.status.value == "ok"
    assert envelope.assistant_payload.intent.value == "general_qa"
    assert envelope.assistant_payload.ui_view.value == "text"
    assert envelope.assistant_payload.result_ref is None
    assert envelope.public_answer == META_HELP_ANSWER
    assert "知识库" not in envelope.public_answer


def test_node80_preserves_clarification_semantics() -> None:
    result = _clarification_wrapper()("turn-p0-clarification-001", "comparison", '["subjects"]')

    envelope = DifyFormalAnswerEnvelope.model_validate_json(result["result"])
    assert envelope.assistant_payload.status.value == "insufficient"
    assert envelope.assistant_payload.intent.value == "comparison"
    assert envelope.assistant_payload.ui_view.value == "text"
    assert "至少两个" in envelope.public_answer

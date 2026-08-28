"""Executable contract tests for Dify node 22's business output wrapper."""

import json
import runpy
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from contracts.orchestration import DifyFormalAnswerEnvelope

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "docs" / "dify" / "code" / "task005c_business_output_wrapper.py"
TURN_REF = "turn-business-wrapper-001"
RESULT_REF = "score-result-wrapper-001"


def _wrapper() -> Callable[[object, object, object, object, object], dict[str, str]]:
    return cast(
        Callable[[object, object, object, object, object], dict[str, str]],
        runpy.run_path(str(WRAPPER))["main"],
    )


def _context_updates(*, populated: bool) -> dict[str, object]:
    return {
        "activeRunRef": None,
        "selectedSubjectRef": None,
        "selectedComparisonId": None,
        "selectedScoreResultId": RESULT_REF if populated else None,
        "selectedView": "score_overview" if populated else None,
        "pendingUploadRef": None,
        "ruleVersionRef": "rule-version-wrapper-001" if populated else None,
    }


def _tool_response(*, status: str = "ok") -> dict[str, object]:
    populated = status == "ok"
    return {
        "requestId": "request-business-wrapper-001",
        "result": {
            "schemaVersion": "business-capability-result.v1",
            "turnRef": TURN_REF,
            "sourceCapability": "score_query",
            "queryIntent": "score_overview",
            "status": status,
            "resultRef": RESULT_REF if populated else None,
            "summaryFacts": {"approvedFact": "synthetic-authoritative"} if populated else {},
            "previewRows": [],
            "evidenceRefs": (
                [
                    {
                        "evidenceId": "evidence-wrapper-001",
                        "kind": "result_snapshot",
                        "sourceRef": "source-wrapper-001",
                        "locator": None,
                    }
                ]
                if populated
                else []
            ),
            "contextUpdates": _context_updates(populated=populated),
            "uiView": "score_overview" if populated else "text",
        },
    }


def _invoke(
    tool_response: dict[str, object],
    *,
    public_answer: str = "模型解释文本",
) -> dict[str, str]:
    return _wrapper()(
        json.dumps(tool_response, ensure_ascii=False, separators=(",", ":")),
        public_answer,
        TURN_REF,
        "score_overview",
        200,
    )


@pytest.mark.parametrize("status", ["ok", "insufficient", "failed"])
def test_node22_emits_exact_formal_envelope_for_ag23_statuses(status: str) -> None:
    tool_response = _tool_response(status=status)

    result = _invoke(tool_response, public_answer="模型不得生成正式业务事实 999")

    assert set(result) == {"result"}
    parsed = json.loads(result["result"])
    envelope = DifyFormalAnswerEnvelope.model_validate(parsed)
    expected_result_ref = RESULT_REF if status == "ok" else None
    assert envelope.assistant_payload.status.value == status
    assert envelope.assistant_payload.intent.value == "score_overview"
    assert envelope.assistant_payload.result_ref == expected_result_ref
    assert envelope.assistant_payload.context_updates.model_dump(
        mode="json", by_alias=True
    ) == _context_updates(populated=status == "ok")
    assert "999" not in envelope.public_answer
    assert "synthetic-authoritative" not in envelope.public_answer
    assert len(result["result"].encode("utf-8")) <= 12_000


def test_node22_is_deterministic_and_copies_only_tool_owned_references() -> None:
    response = _tool_response()

    first = _invoke(response)
    second = _invoke(response)

    assert first == second
    payload = json.loads(first["result"])["assistantPayload"]
    tool_result = cast(dict[str, object], response["result"])
    assert payload["resultRef"] == tool_result["resultRef"]
    assert payload["contextUpdates"] == tool_result["contextUpdates"]


@pytest.mark.parametrize("location", ["response", "result", "context"])
def test_node22_rejects_extra_fields(location: str) -> None:
    response = _tool_response()
    if location == "response":
        response["providerRaw"] = "forbidden"
    elif location == "result":
        cast(dict[str, object], response["result"])["modelScore"] = 100
    else:
        result = cast(dict[str, object], response["result"])
        cast(dict[str, object], result["contextUpdates"])["forgedRef"] = "ref-forged-001"

    with pytest.raises(ValueError, match="business output wrapper invalid"):
        _invoke(response)


def test_node22_rejects_forged_turn_and_result_references() -> None:
    wrong_turn = _tool_response()
    cast(dict[str, object], wrong_turn["result"])["turnRef"] = "turn-forged-001"
    with pytest.raises(ValueError, match="turnRef mismatch"):
        _invoke(wrong_turn)

    invalid_result = _tool_response()
    cast(dict[str, object], invalid_result["result"])["resultRef"] = "../forged-result"
    with pytest.raises(ValueError, match="resultRef invalid"):
        _invoke(invalid_result)


def test_node22_discards_model_private_reasoning_without_echoing_it() -> None:
    result = _invoke(
        _tool_response(), public_answer="<think>private-chain</think>"
    )

    assert "private-chain" not in result["result"]
    assert "<think>" not in result["result"]


def test_node22_rejects_tool_private_reasoning_without_echoing_it() -> None:
    response = _tool_response()
    private_marker = "<think>private-chain</think>"
    result = cast(dict[str, object], response["result"])
    result["summaryFacts"] = {"note": private_marker}

    with pytest.raises(ValueError) as exc_info:
        _invoke(response)

    assert "private-chain" not in str(exc_info.value)


def test_node22_rejects_non_success_http_status_before_wrapping() -> None:
    body = json.dumps(_tool_response(), separators=(",", ":"))
    with pytest.raises(ValueError, match="status_code invalid"):
        _wrapper()(body, "公开解释", TURN_REF, "score_overview", 502)
    with pytest.raises(ValueError, match="status_code invalid"):
        _wrapper()(body, "公开解释", TURN_REF, "score_overview", True)


def test_node22_rejects_oversized_tool_body_and_model_answer() -> None:
    oversized = _tool_response()
    oversized["requestId"] = "x" * 64_000
    with pytest.raises(ValueError, match="tool response size invalid"):
        _invoke(oversized)

    with pytest.raises(ValueError, match="public_answer size invalid"):
        _invoke(_tool_response(), public_answer="x" * 8_001)


def test_node22_rejects_mutated_terminal_facts() -> None:
    response = deepcopy(_tool_response(status="failed"))
    result = cast(dict[str, object], response["result"])
    result["summaryFacts"] = {"forged": "business fact"}

    with pytest.raises(ValueError, match="terminal result facts invalid"):
        _invoke(response)

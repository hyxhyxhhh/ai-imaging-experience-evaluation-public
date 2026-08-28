"""Performance-focused Dify prompts keep the frozen machine contracts."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE01 = ROOT / "docs" / "dify" / "prompts" / "task005c-query-plan-v2.md"
NODE11 = ROOT / "docs" / "dify" / "prompts" / "task-dify-knowledge-explainer-v2.md"


def _prompt(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("```text\n", 1)[1].rsplit("\n```", 1)[0]


def test_node01_prompt_is_bounded_and_preserves_full_query_plan_contract() -> None:
    prompt = _prompt(NODE01)
    assert len(prompt) <= 1800
    for field in (
        "schemaVersion",
        "intent",
        "runRef",
        "subjects",
        "scope",
        "filters",
        "presentation",
        "ambiguities",
        "missingFields",
    ):
        assert f'"{field}"' in prompt
    assert "general_qa=text" in prompt
    assert "rule_query=rule_answer" in prompt
    assert "不得补造对象" in prompt
    assert "不得因尚未检索资料而填写 missingFields" in prompt


def test_node11_prompt_is_bounded_and_preserves_formal_knowledge_semantics() -> None:
    prompt = _prompt(NODE11)
    assert len(prompt) <= 2800
    for response_mode in (
        "exact_fact",
        "definition",
        "relation",
        "formula_rule",
        "list",
        "comparison",
        "explanation",
        "summary",
        "analysis",
    ):
        assert response_mode in prompt
    assert "固定机器状态头" in prompt
    assert "supported、conflict、insufficient" in prompt
    assert "不得编造精确数值" in prompt
    assert "不同阶段、指标、模式或对象" in prompt
    assert "不能用“可推断”把它写成正式结论" in prompt
    assert "answer_plan_json" in prompt
    assert "它不是 evidence" in prompt
    assert "不得所有问题套同一组标题" in prompt
    assert "Answer Plan" in prompt
    assert "最小私有 handoff" in prompt
    assert "[KNOWLEDGE_HANDOFF_V1:supported]" in prompt
    assert "不要生成结束标记" in prompt
    assert "不得输出 JSON" in prompt
    assert "不得输出" in prompt and "<think>" in prompt

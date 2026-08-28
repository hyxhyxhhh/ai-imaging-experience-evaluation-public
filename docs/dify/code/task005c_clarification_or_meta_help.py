"""Dify node 80: controlled clarification and meta/help response."""

import json

_META_HELP_ANSWER = (
    "我是影像体验评测助手，面向影像体验评测知识、规则标准、评测结果"
    "和受控分析提供支持。\n\n"
    "我可以帮助你：\n"
    "- 查询已审批的影像体验评测知识、指标、定义和标准；\n"
    "- 解释已有评测结果、评分依据和适用边界；\n"
    "- 在已授权范围内查询任务状态、质量问题和对比结果；\n"
    "- 把问题整理成可执行的评测或复核方向。\n\n"
    "你可以直接问：“人像大师拍后预览帧率的标准是多少？”或"
    "“请简要说明影像体验评测项目的核心目标”。"
)


def _envelope(turn_ref, intent, status, public_answer):
    payload = {
        "schemaVersion": "assistant-payload.v1",
        "turnRef": turn_ref,
        "intent": intent,
        "status": status,
        "uiView": "text",
        "resultRef": None,
        "contextUpdates": {},
    }
    return {
        "result": json.dumps(
            {
                "schemaVersion": "formal-chat-output.v1",
                "assistantPayload": payload,
                "publicAnswer": public_answer,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    }


def main(turn_ref: str, intent: str, missing_fields_json: str) -> dict:
    fields = json.loads(missing_fields_json or "[]")
    if not isinstance(fields, list):
        fields = []

    # Node 02 is the only producer of this path. A general_qa with no missing
    # fields can reach the ELSE branch only through its controlled meta_help
    # route; ordinary general_qa is routed to knowledge retrieval.
    if intent == "general_qa" and not fields:
        return _envelope(turn_ref, "general_qa", "ok", _META_HELP_ANSWER)

    public_answer = "请补充需要查询的机型、评测任务或分析范围，我会继续处理。"
    if intent == "comparison":
        public_answer = (
            "请告诉我至少两个需要对比的机型或评测对象，例如：对比 CN5C 与 VIVO V60 的基础档位。"
        )
    elif intent in {"score_overview", "score_detail", "score_explain", "data_quality"}:
        public_answer = "请告诉我要查看的机型或评测对象，例如：CN5C 的基础档位是多少？"
    elif intent in {"run_analyze", "run_status"}:
        public_answer = "请告诉我要查看的评测任务或运行批次。"
    return _envelope(turn_ref, intent, "insufficient", public_answer)

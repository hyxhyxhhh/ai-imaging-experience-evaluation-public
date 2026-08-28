"""Deterministic public copy for non-factual formal orchestration states."""

from contracts.orchestration import AssistantPayloadStatus, QueryIntent


def controlled_formal_markdown(
    intent: QueryIntent,
    status: AssistantPayloadStatus,
) -> str:
    """Return copy that cannot introduce Provider-supplied business facts."""

    if status is AssistantPayloadStatus.CONFLICT:
        return "检索到的已审批资料存在实质冲突，暂不形成唯一结论，请复核相关来源。"
    if status is AssistantPayloadStatus.FAILED:
        return "本次处理未完成，请稍后重试。"

    clarification = {
        QueryIntent.GENERAL_QA: "请补充要查询的影像体验主题或术语。",
        QueryIntent.RULE_QUERY: "请补充要查询的规则、指标或适用场景。",
        QueryIntent.RUN_ANALYZE: "请补充需要分析的评测对象、运行批次和范围。",
        QueryIntent.RUN_STATUS: "请补充需要查询的运行批次或任务标识。",
        QueryIntent.SCORE_OVERVIEW: "请补充需要查询基础档位的对象或运行批次。",
        QueryIntent.SCORE_DETAIL: "请补充需要查看的对象、运行批次或评分项。",
        QueryIntent.COMPARISON: "请至少提供两个对比对象，或明确查询全部机型。",
        QueryIntent.SCORE_EXPLAIN: "请补充需要解释的对象、运行批次或评分结果。",
        QueryIntent.DATA_QUALITY: "请补充需要检查的数据对象，或明确检查当前整批数据。",
        QueryIntent.REPORT_DRAFT: "请补充报告范围、对象和对应运行批次。",
    }
    insufficient = {
        QueryIntent.GENERAL_QA: "已审批资料中暂未检索到足以支持该问题的依据。",
        QueryIntent.RULE_QUERY: "已审批资料中暂未找到可定位的适用规则依据。",
        QueryIntent.RUN_ANALYZE: "当前尚无足够的运行事实完成分析。",
        QueryIntent.RUN_STATUS: "当前未找到对应的运行状态记录。",
        QueryIntent.SCORE_OVERVIEW: "当前缺少形成基础档位结果所需的权威测量事实。",
        QueryIntent.SCORE_DETAIL: "当前缺少形成评分明细所需的权威测量或规则事实。",
        QueryIntent.COMPARISON: "当前可用事实不足以完成所选对象的同口径对比。",
        QueryIntent.SCORE_EXPLAIN: "当前缺少已绑定的权威评分结果，无法生成计算说明。",
        QueryIntent.DATA_QUALITY: "当前缺少可供质量检查的权威测量事实。",
        QueryIntent.REPORT_DRAFT: "当前事实不足以形成报告草稿。",
    }
    if status is AssistantPayloadStatus.CLARIFICATION_REQUIRED:
        return clarification[intent]
    if status is AssistantPayloadStatus.INSUFFICIENT:
        return insufficient[intent]
    if status is AssistantPayloadStatus.OK:
        return "业务结果已生成，正文将由服务端权威结果重建。"
    raise AssertionError(f"Unhandled assistant payload status: {status}")

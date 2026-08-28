# ADR-0002 未清洗 Dify 测试智能体边界

状态：accepted
日期：2026-08-04

## 背景

Dify Chatflow Service API 的 Base URL、Bearer 鉴权、streaming chat-messages、SSE 事件、会话 ID、引用资源和 readiness 契约已经确认；当前唯一知识库尚未完成清洗和正式发布门禁。直接把检索命中映射为 `success/confirmed` 会制造错误的正式知识语义。

## 决策

1. 默认 `fake` profile 不变。真实网络同时要求 `APP_ENV=dify_test`、`DIFY_PROVIDER=dify_test`、固定 Service API Base URL `https://dify-service.example.com/v1`、Key、预期 Dataset ID 和 `uncleaned_test` 状态；只允许 HTTPS、无查询参数地址，明确拒绝管理页面域名 `https://dify.example.com/v1`。readiness 必须确认 `advanced-chat`、引用开关启用且无额外输入变量。
2. 引用采用企业 Dify 官方两级契约：首选 `message_end.metadata.retriever_resources`；仅当 SSE 引用为空且已取得 message/conversation ID 时，调用 `GET /messages`，使用相同固定 user 和 conversation ID 查询，并同时精确匹配 `message.id` 与 `conversation_id` 后读取该记录的 `retriever_resources`。禁止采用“最新消息”，禁止从 `node_finished`/`workflow_finished` 任意节点输出提取引用。
3. 历史消息兜底最多 3 次、总预算不超过 2 秒，只重试幂等 GET；`POST /chat-messages` 始终只发送一次。历史响应沿用 identity 编码、原始字节增量读取、响应大小和引用数上限；超时、超限、压缩、非法格式或非预期 Dataset 均返回脱敏 502，不保存助手消息。
4. 未清洗检索命中使用 `AnswerStatus.UNVERIFIED` 与 `CitationDataStatus.UNVERIFIED`；ruleVersion 必须为空。Provider 只保留 dataset/document/segment ID 与 document name，丢弃历史消息中的 answer、query、inputs、content、score 和其他原始字段；来源定位只包含 Dify document/segment ID 和“平台检索定位，不是原始文档正式定位”说明。
5. Citation knowledgeId 使用 `dify:{dataset_id}:{document_id}:{segment_id}` 稳定派生；Adapter 去重，ChatService 再检查全局唯一性和 conflict 不同 ID 数量。
6. Provider conversation ID 从已保存 AssistantAnswer 中由 Repository 显式读取，再作为 Gateway 参数传入；Adapter 不维护不可追溯的会话字典。
7. Dify SSE 设置响应字节、单事件、事件数、引用数和回答长度上限；流式 POST 不自动重试。`agent_thought` 永久丢弃；最终 message 中的 `<think>…</think>` 或未闭合推理块也必须在进入 AssistantAnswer、Repository、API 前确定性剥离；未知事件只记录脱敏类型。
8. 浏览器只请求 FastAPI。Key、Provider 原始错误、retriever content 和 thought 不进入 API、日志、fixture、截图、OpenAPI 或 Git。
9. `/chat-messages/{task_id}/stop` 暂不实现；前端取消不宣称停止 Dify 生成。

## 影响

- Pydantic/OpenAPI/TypeScript 新增 unverified 与知识状态；Fake 原语义不变。
- httpx 成为生产 Adapter 的正式依赖。
- 真实 smoke 只能由本机 `.env` 显式开启，证据文件只保存脱敏元数据并被 Git 忽略。
- 未清洗 Dify POC 通过也不代表正式知识、评分、审批或报告能力完成。

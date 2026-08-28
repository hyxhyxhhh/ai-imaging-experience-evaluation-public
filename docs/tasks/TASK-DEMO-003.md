# TASK-DEMO-003 Dify 中心化编排契约与业务工具桥接

状态：done
实施者：Codex 开发对话
审查：独立 Codex Review 对话
Dify 流程配置：本 Review/Dify 编排对话在后端契约就绪后执行
关联里程碑：M1/M2 受控预演，不计入 M0 完成率
关联决策：DEC-008、ADR-0003

## 背景和目标

当前真实 Dify Chatflow 已能以 `unverified` 语义接入 WebDemo，但链路只支持基础知识问答；FastAPI 仍在 Dify 之前调用 `ModelGateway` 做简化意图解析，Dify 请求 `inputs` 为空，所有本地会话共用固定 Provider user，Web 只能展示答案文本和知识引用。

本任务只建立下一阶段所需的最小纵向桥接：冻结 Dify 结构化语义、FastAPI 业务工具结果和 Web 结构化展示的版本化契约；增加一个默认关闭的受控编排 profile；让该 profile 把原始自然语言直接交给 Dify，并严格接收 `workflow_finished.outputs.assistant_payload`。使用 Fake 业务结果完成离线闭环，为后续工作簿解析、唯一确定性评分引擎和正式 Dify 图编排提供稳定接口。

## 工作归属

### 开发对话

- 实现本任务的 contracts、FastAPI/领域桥接、Dify Adapter、Fake 业务结果、Web 结果壳和自动化测试；
- 不登录或修改企业 Dify 页面，不发布流程，不执行真实评分；
- 完成后保持本任务为 `review`，提供完整 diff、测试、浏览器和安全证据。

### 本 Review/Dify 编排对话

- 独立审查开发实现，只输出 P0-P3 findings；
- 在工具契约、可达地址和鉴权门禁满足后，按 ADR-0003 配置 Dify 节点、提示词、分支和输出；
- Dify 页面操作与代码实现不并发修改同一事实源；未取得真实工具地址前不发布伪评分流程。

## 范围

1. 新增 `query-plan.v1` 契约，覆盖 ADR-0003 的十类意图、TestRun 引用、主体/竞品、阶段、负载状态、KEP/KEI/指标、筛选/排序、展示偏好、歧义和缺失字段。
2. 新增 `assistant-payload.v1` 契约，字段至少包含：
   - `schemaVersion`；
   - 服务端当前轮次引用 `turnRef`；
   - `intent`；
   - `status`：`ok | clarification_required | insufficient | failed`；
   - `uiView`：`text | rule_answer | run_status | score_overview | score_detail | comparison_chart | quality_summary | report_draft`；
   - 可空 `resultRef`；
   - 只含引用值的 `contextUpdates`。
3. 新增统一业务工具返回契约，至少包含 `turnRef`、`sourceCapability`、`queryIntent`、`status`、可空 `resultRef`、`summaryFacts`、最多 20 行 `previewRows`、`evidenceRefs`、`contextUpdates` 和 `uiView`；限制字段类型、总大小、列表数量和字符串长度，拒绝任意嵌套 Provider JSON。
4. 引入默认关闭的受控编排 profile。该 profile 下 FastAPI 将原始用户问题直接交给 Dify，不预先调用 `ModelGateway.extract_intent`；现有 Fake 与已验收 `dify_test/basic_qa` 路径保持可回归、可回滚。
5. Provider user 由本地 conversation ID 稳定派生为不含 PII 的 opaque ID；不同本地会话必须不同，同一会话必须稳定。仍由服务端生成，前端不得传入或覆盖。
6. Dify 请求 `inputs` 只传版本化、限长的受控上下文 JSON 和客户端契约版本；不得传整份工作簿、评分明细、知识正文、凭据或任意前端对象。
7. Adapter 增量消费 SSE 时，只从 `workflow_finished.data.outputs.assistant_payload` 读取结构化业务输出；对象缺失、重复、超限、版本错误、枚举错误、非法 `resultRef`，或 `resultRef/uiView/contextUpdates` 与后端已有结果快照不一致时返回脱敏 502，且不保存助手消息。Provider 不得凭空创建或覆盖正式业务 ID。
8. `message_end.metadata.retriever_resources` 及 ADR-0002 历史消息兜底继续是唯一 Dify Citation 来源。`assistant_payload`、`node_finished` 和工具输出中的 `evidenceRefs` 都不得转换为 Citation。
9. 增加 `BusinessCapabilityGateway` 领域边界及 Fake 实现，按 ADR-0003 预留七项能力；本任务只需用脱敏 synthetic fixture 实现足以验证 `score_overview`、`comparison_chart`、`quality_summary` 和 clarification 的确定性假结果，不实现评分公式。
10. 增加版本化的 Dify 服务端工具 POST 端点，分别映射七项领域能力。端点默认关闭，只在显式工具 profile、独立 `DIFY_TOOL_API_TOKEN` 和完整配置同时成立时启用；只接受 `Authorization: Bearer` 服务端鉴权，不开放浏览器 CORS，不复用 Dify 应用 API Key。离线测试只使用 synthetic token 和 Fake Gateway。
11. 增加由 `resultRef` 查询结构化结果的 FastAPI 只读端点和进程内 Fake repository；Chat API 只返回自然语言答案、`assistantPayload` 与原有 Citation，不把完整结果复制进消息。
12. Web 根据 `uiView + resultRef` 获取并渲染最小类型化结果壳：分数总览卡、竞品对比图/表、质量问题列表和追问提示。必须有 loading、empty、error、stale/unknown resultRef 和移动端状态；不在前端计算分数。
13. OpenAPI 生成 TypeScript 类型并加入漂移门禁；新增后端、前端和 Playwright Fake 回归。

## 非范围

- 不解析或上传真实 XLSX/CSV，不创建 TestRun/MeasurementResult/ScoreResult 正式表；
- 不实现或复制任何真实公式、权重、阈值、准出线、MP Block 或正式分数；
- 不建立 PostgreSQL/Alembic，不把进程内 Fake result 伪装为持久化；
- 不在 Dify `Code` 节点或后端 Fake 中写业务公式；
- 不修改、清洗或发布当前 Dataset，不把未清洗命中升级为 confirmed；
- 不登录、编排或发布真实 Dify Chatflow，不执行真实 Dify smoke；
- 不完成大公司级视觉重设计；本任务只建立可支撑后续视觉升级的结果组件和布局边界；
- 不实现报告审批/发布、Jira、TranAI、Provider stop、跨进程恢复或正式权限体系；
- 不改变现有 M0 任务完成状态，不宣称 M1/M2 已完成。

## 契约示例

### Dify 内部 QueryPlan

```json
{
  "schemaVersion": "query-plan.v1",
  "intent": "comparison",
  "runRef": {"mode": "active", "rawMention": "这次"},
  "subjects": [
    {"rawMention": "CN7C", "role": "subject"},
    {"rawMention": "Reno15", "role": "competitor"}
  ],
  "scope": {
    "phases": ["post_capture"],
    "loadStates": ["long_decay"],
    "kepMentions": [],
    "keiMentions": [],
    "metricMentions": []
  },
  "filters": {
    "scoreMin": null,
    "scoreMax": null,
    "topN": 10,
    "sortBy": "score_gap",
    "sortOrder": "desc"
  },
  "presentation": {
    "view": "comparison_chart",
    "detailLevel": "normal",
    "includeExplanation": true,
    "includeEvidence": true
  },
  "ambiguities": [],
  "missingFields": []
}
```

### FastAPI 业务工具返回

```json
{
  "schemaVersion": "business-capability-result.v1",
  "turnRef": "turn-demo-001",
  "sourceCapability": "comparison_query",
  "queryIntent": "comparison",
  "status": "ok",
  "resultRef": "comparison-demo-001",
  "summaryFacts": {},
  "previewRows": [],
  "evidenceRefs": [],
  "contextUpdates": {"selectedComparisonId": "comparison-demo-001"},
  "uiView": "comparison_chart"
}
```

### Dify 对 Web 的受控输出

```json
{
  "schemaVersion": "assistant-payload.v1",
  "turnRef": "turn-demo-001",
  "intent": "comparison",
  "status": "ok",
  "resultRef": "comparison-demo-001",
  "uiView": "comparison_chart",
  "contextUpdates": {"selectedComparisonId": "comparison-demo-001"}
}
```

字段命名以最终 Pydantic alias/OpenAPI 为准，但三个版本字符串和语义不得在实现中静默改变。

## 输入和依赖

- `AGENTS.md`、Codex 调整附录、MASTER PLAN、DECISION LOG；
- ADR-0002、ADR-0003、TASK-DEMO-001、TASK-DEMO-002；
- 当前 Pydantic/OpenAPI/TypeScript 契约、ChatService、Dify Adapter、InMemoryRepository 与 Web Chat；
- 企业 Dify 已确认的 Chatflow SSE、`workflow_finished.data.outputs` 和 Citation 契约；
- 受控工作簿画像仅用于冻结字段/意图，不读取或返回其中真实测量正文。

## 影响模块

- `src/contracts/`：QueryPlan、AssistantPayload、BusinessResult、context/evidence refs；
- `src/imaging_domain/`：编排会话路径、BusinessCapabilityGateway、result repository；
- `src/provider_adapters/dify.py`：opaque user、inputs、workflow output 白名单解析；
- `apps/api/`：显式 profile、Dify Tool/Chat/Result API、OpenAPI、错误语义；
- `apps/web/src/`：生成 DTO、结果查询与四类最小视图；
- `tests/`：contracts、domain、Adapter 对抗、API、Web 单测和 Playwright；
- `README.md` 与本任务：启动方式、限制和验证证据。

## 验收条件

- [x] 默认 FakeProvider 和现有 `dify_test/basic_qa` 回归不访问新增真实服务且行为不变；
- [x] 受控编排 profile 默认关闭，未配置时在发网前明确失败；
- [x] 受控编排 profile 的一次用户请求不会调用 `ModelGateway.extract_intent`；
- [x] 同一会话 Provider user 稳定、不同会话隔离，且不包含原始 conversation ID/个人信息；
- [x] Dify inputs 只包含冻结字段，超长/非法页面上下文在发网前拒绝；
- [x] 只接受一次合法 `workflow_finished.outputs.assistant_payload`，所有越界输出均在保存助手消息前拒绝；
- [x] `assistant_payload`/工具 `evidenceRefs` 不会进入 Citation，原 Citation 两级契约保持通过；
- [x] Dify Tool API 默认关闭；缺少/错误 token、浏览器跨域、超限请求和未知 capability 均被拒绝，错误不泄露 token 或业务正文；
- [x] `resultRef/uiView/contextUpdates` 必须绑定已存在的同一后端结果快照，Provider 伪造或串线时不保存助手消息；
- [x] Fake 业务结果可驱动四类 Web 视图，完整结果通过 `resultRef` 获取而非由 LLM 文本解析；
- [x] unknown/stale resultRef、加载失败、空结果、clarification 和移动端都有确定性 UI；
- [x] OpenAPI/TypeScript 契约无漂移，后端全量、前端单测/build 和强制自启动 Playwright 通过；
- [x] 日志、错误、fixture、截图、OpenAPI、dist 和 Git 不含 Key、真实工作簿正文、Provider 节点原始输出或思维过程；
- [x] 任务完成时仍保持 `review`，由本对话进行独立审查后再决定是否进入真实 Dify 编排。

## 必测用例

- 编排 profile 绕过 ModelGateway；旧 profile 仍按原路径执行；
- Provider opaque user 的稳定性、会话隔离、格式和不可逆原值检查；
- inputs 白名单、大小/深度/字符串限制和前端不可覆盖；
- `workflow_started/node_started/node_finished` 不映射输出；合法单个 `workflow_finished` 可解析；
- 缺少、重复、字符串伪 JSON、未知版本、未知枚举、非法 resultRef、超大/深层 payload；
- `workflow_finished` 结构化输出与 `message_end` 文本/会话 ID/Citation 的顺序组合和错配；
- 工具 evidence 与 Dify Citation 分离；非预期 Dataset 仍拒绝；
- Tool API 的 disabled/无 token/错 token/正确 synthetic token、请求限长、能力白名单与无 CORS；
- Provider 伪造、跨会话复用或错配 `resultRef/uiView/contextUpdates` 时拒绝；
- Fake score/comparison/quality/clarification 结果 API 与视图；stale/unknown resultRef；
- 刷新、取消、API 断开、桌面/平板/390px 移动端和控制台零 error；
- 默认/空配置零真实网络、敏感值扫描和 Git 忽略回归。

## 风险、门禁和回滚

- 风险：把 Provider 任意输出当成前端指令。控制：唯一字段路径、单次输出、Pydantic 严格模式、版本/枚举/大小白名单。
- 风险：Dify 与 Web 看到不同结果。控制：`resultRef` 指向同一后端快照；Dify 只获得有限摘要，Web 从后端读取类型化结果。
- 风险：两次模型理解产生冲突。控制：新 profile 不再执行 Dify 前 ModelGateway；确定性实体解析和缺参校验由工具端完成。
- 风险：Dify HTTP 节点无法访问本机 FastAPI。门禁：真实编排前必须提供企业网络可达 HTTPS 地址及服务端鉴权；`127.0.0.1`、浏览器地址和临时假地址均不允许写入已发布流程。
- 风险：Fake 结果被误认为真实评分。控制：Fake profile、synthetic 标识和非持久 result repository；禁止真实 Dify smoke/发布，直到后续评分任务完成。
- 回滚：关闭新编排 profile，恢复现有 Fake 或 `dify_test/basic_qa` 装配；本任务不含数据库 migration 或外部写入，契约提交可独立回退。

## 后续任务（不在本任务内）

1. 冻结清洗后规则卡与机器规则注册表的同源 Schema；
2. 建立 TestRun/工作簿画像、字段映射、质量校验和持久化纵向切片；
3. 选取经专家确认的代表性公式族，实现唯一确定性评分引擎并复算；
4. 由本对话在 Dify 页面配置 QueryPlan、校验、条件分支、知识检索、HTTP 工具、聚合、解释和 Direct Reply；
5. 在真实结果契约稳定后，再独立进行对标 ChatGPT、豆包、DeepSeek 的 Web 信息架构和视觉重设计。

## 实施记录

- 2026-08-05：用户确认 Dify 中心化解析、唯一 FastAPI 确定性评分引擎和 `workflow_finished.outputs.assistant_payload` 三项架构决策；建立 ADR-0003 与本任务，尚未修改运行时代码或真实 Dify 流程。
- 2026-08-05：在干净起点 `19bf7ab` 上实现 `query-plan.v1`、`assistant-payload.v1`、BusinessCapability/Result/Snapshot、受控页面上下文和 evidence ref 契约，并重新生成 OpenAPI/TypeScript DTO。
- 2026-08-05：增加默认关闭的 `orchestration_demo` profile。新路径把原始问题直接交给编排 Gateway，测试用禁止调用的 ModelGateway 证明不会执行第二次意图分类；旧 Fake 与 `dify_test/basic_qa` 路径保持原装配和回归。
- 2026-08-05：增加 HMAC 派生 opaque Provider user、进程内类型化结果仓库、七项独立 Bearer 鉴权 Dify Tool API、Fake Business Gateway 和零网络 FakeOrchestration。
- 2026-08-05：Dify Adapter 只白名单读取一次 `workflow_finished.data.outputs.assistant_payload`，并在保存助手消息前完成版本、枚举、大小、字段和结果快照绑定校验；Citation 仍只来自 ADR-0002 的 SSE/精确历史消息路径。
- 2026-08-05：Web 增加分数总览、竞品对比、质量摘要和缺参澄清四类结果壳，按 `resultRef` 查询 FastAPI，不解析模型 Markdown，也不在前端计算分数。
- 2026-08-05：实际浏览器检查发现 Ant Design `Progress.trailColor` 废弃 warning，改为 `railColor` 后在新标签页复验控制台 warning/error 均为 0。
- 2026-08-05：最终 diff 自查发现缺少 `Content-Length` 的 chunked Tool 请求可能绕过预解析限长；改为要求 Tool POST 提供 1—32000 字节的有效长度，增加无长度流式请求 411 对抗回归。
- 2026-08-05：形成实现提交 `6a62989` 与 Web/E2E 提交 `2c9f019`；未登录、修改或发布 Dify，未读取 `.env`，未执行真实 Dify smoke。
- 2026-08-06：独立 Review 报告 2 个 P1、2 个 P2：业务成功意图可绕过 `resultRef`、同会话旧结果可错配复用、Gateway 失败前过早记录解析/路由完成、Tool OpenAPI 未声明 Bearer 鉴权。本轮逐项建立对抗回归并修复，任务状态继续保持 `review`。
- 2026-08-06：新增成功意图/视图/resultRef/Citation 与 AssistantAnswer/AssistantPayload 双层状态矩阵。知识成功回答无业务结果时必须有受控 Citation；计分、对比、质量、运行和报告类成功回答必须绑定类型化结果，非 `ok` payload 不得伪装成成功回答。
- 2026-08-06：每次 Chat 请求由 FastAPI 生成独立 `turnRef`，Dify inputs、Tool 请求/结果、后端快照和最终 `assistantPayload` 必须一致；快照同时绑定来源 capability 和 query intent，旧轮次或错能力结果在保存助手消息前拒绝。
- 2026-08-06：解析/路由 completed 事件延后到 Gateway 返回、Pydantic 校验、当前轮次结果绑定和 Citation 校验全部成功之后；失败请求只保留 `message.received`、`input.validated`、`answer.failed`。
- 2026-08-06：七个 Tool API 改用 FastAPI `HTTPBearer/Security`，生成 OpenAPI 的七个操作均声明 `DifyToolBearer`；运行时仍执行独立 token、Origin、Content-Length 与请求限长门禁。
- 2026-08-06：第二轮独立复审确认上一轮四项 finding 关闭，同时新增 2 个 P1：旧 `basic_qa/dify_test` 可借 `assistantPayload` 绕过成功引用，非 `ok` payload/snapshot 可绑定并展示分数结果。本轮加入原样攻击回归后修复，任务继续保持 `review`。
- 2026-08-06：旧基础问答路径明确拒绝 `assistantPayload`，`success` 独立要求受控 Citation；AssistantPayload、BusinessCapabilityResult、BusinessResultSnapshot 统一执行全状态矩阵，clarification 只允许 `text + ClarificationData`，insufficient/failed 禁止 resultRef、业务视图、结果事实和 contextUpdates。
- 2026-08-06：Tool Gateway 输出和 InMemory 结果仓库写入均重新执行 Pydantic 校验；Web 对 insufficient/failed 增加防御性门禁，不发起 resultRef 请求、不渲染结构化结果。
- 2026-08-06：第三轮独立复审确认上一轮两项 P1 关闭，同时新增 1 个 P1、2 个 P2：Dify 文本可与后端分数快照矛盾、澄清快照仍可携带 evidenceRefs、对抗测试扫描完整随机 JSON 导致随机失败。本轮逐项建立稳定回归并修复，任务继续保持 `review`。
- 2026-08-06：带 resultRef 的业务回答不再保存或展示 Provider 的 answer/limitations；FastAPI 从当前已绑定 BusinessResultSnapshot 生成公开正文和 synthetic 限制，使正文与结果卡共享唯一后端事实。知识问答无 resultRef 时仍保留 Citation 约束下的 Dify 文本。
- 2026-08-06：clarification 快照新增 evidenceRefs 空集合门禁；随机断言改为检查具体角色和 answer 字段，原不稳定用例连续执行 20 次全部通过。
- 2026-08-06：独立 Review 完整复验 `67b60d3..607715a`，确认上一轮 1 个 P1、2 个 P2 全部关闭，未发现新的 P0/P1/P2；唯一 P3 为已知限制中的旧 bundle 数值，现改为只登记大于 500 kB warning，避免非契约性体积微调造成台账漂移。按任务流程将状态更新为 `done`。

## 契约、数据和状态影响

- Pydantic 仍是服务端事实源；公开 JSON 使用 camelCase，生成 DTO 漂移门禁通过。
- Chat 响应只新增可选 `assistantPayload`，完整 BusinessResultSnapshot 只从同一会话的 result endpoint 读取。
- `assistant-payload.v1`、BusinessCapabilityRequest/Result 和 BusinessResultSnapshot 增加必填 `turnRef`；业务结果增加 `sourceCapability/queryIntent`，在本任务进入正式验收前完成生成 DTO 同步。
- 成功状态使用显式意图—视图矩阵；`resultRef` 不再只是会话级所有权引用，而是绑定当前服务端轮次、来源能力、查询意图、状态、视图和上下文更新。
- synthetic 结果只存在进程内仓库，服务重启即清空；无数据库、migration 或正式 ScoreResult。
- Tool API 与 Dify App API Key 分离；相同 secret 会使 Tool API 保持关闭。
- 默认 `development/fake` 和既有 `dify_test` 状态不变；新 profile 只有显式环境、Provider、开关和 Provider user secret 同时有效时才启用。

## 完整验证命令与结果

本机 shell 未自动暴露 `uv`，验证时使用官方本机 uv 安装目录的绝对路径，没有修改系统配置。以下为 2026-08-06 第三轮 Review 修复后的实际复验结果；业务正文改由后端快照生成后，人工检查新分数/移动对比截图，再更新受控 golden：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 34 packages checked |
| `uv run ruff check .` | 0 | All checks passed |
| `uv run pytest` | 0 | 131 passed |
| `uv run mypy apps src tests scripts` | 0 | 38 source files，无问题 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | lockfile 不变，already up to date |
| `pnpm --dir apps/web contracts:check` | 0 | 生成契约与受控 OpenAPI 一致 |
| `pnpm --dir apps/web lint` | 0 | contracts check + ESLint，无 warning |
| `pnpm --dir apps/web test` | 0 | Vitest 19/19 |
| `pnpm --dir apps/web build` | 0 | build 成功；653.76 kB chunk warning 仍登记为限制 |
| `pnpm --dir apps/web exec playwright test --update-snapshots` | 0 | 7/7；人工检查后更新分数与移动对比 golden |
| `pnpm --dir apps/web exec playwright test` | 0 | `reuseExistingServer:false` 强制自启动，7/7 |
| 默认/空编排配置 ASGI 零网络探针 | 0 | 禁止 DNS/外部解析后：默认 `200 ready FakeProvider`；空编排配置 `503 not_ready DifyOrchestration` |
| 显式清空 Dify 环境变量后 `uv run python scripts/dify_smoke.py` | 2 | 发网前退出，提示 smoke disabled；未加载 `.env`，按本任务要求未执行真实 smoke |
| `git diff --check` | 0 | 无空白错误 |

## 浏览器验证与截图

- 应用内浏览器实际跑通四条 synthetic 快捷入口：分数总览显示 83/100 的类型化占位结构；竞品对比显示 Synthetic-A/B；质量摘要显示受控 issue；缺参澄清只显示 `activeRunRef/subject`。
- 使用 1440×900、1024×768、390×844 响应式覆盖检查；精确 viewport Playwright 均验证无横向溢出，移动导航收起且输入区不遮挡结果。
- 2026-08-06 实际浏览器再次逐一提交四类 synthetic 问题；分数 83、Synthetic-A、Synthetic 字段缺失和 `activeRunRef/subject` 均来自类型化结果视图。短暂断开 API 后页面稳定显示 `API 不可用` 和 `requestId: unknown-request`；恢复服务后 `FakeOrchestration/API 可用`，控制台 warning/error 为 0。
- 2026-08-06 第二轮 P1 修复后再次在 1440×900、390×844、1024×768 验证四类视图和 API 断开/恢复；正常结果仍可加载，恢复后控制台 warning/error 为 0。`insufficient/failed` 恶意 resultRef 的“不请求、不渲染”由独立 Vitest 对抗用例覆盖。
- 2026-08-06 第三轮 P1 修复后实际核对正文与结果卡：分数正文/卡片均为 83/100，对比正文/卡片均为 Synthetic-A 76、Synthetic-B 83，质量与澄清正文也由对应类型化快照生成；390px 无横向溢出，控制台 warning/error 为 0。
- 第三轮首次 Playwright 复跑如实发现 3 处因正文与卡片事实一致而产生的非精确定位歧义，以及 2 张受控 golden 的预期视觉变化；改为精确定位、人工检查截图后更新 golden，再以 `reuseExistingServer:false` 正常模式复跑 7/7。
- 运行截图（被 `.gitignore` 忽略，不提交）：
  - `tests/artifacts/web-demo/orchestration-score-1440x900.png`
  - `tests/artifacts/web-demo/orchestration-comparison-390x844.png`
  - `tests/artifacts/web-demo/orchestration-quality-1440x900.png`
  - `tests/artifacts/web-demo/orchestration-clarification-1440x900.png`
  - `tests/artifacts/web-demo/orchestration-tablet-1024x768.png`
- 受版本控制 golden：
  - `apps/web/tests/__screenshots__/chromium/chat.spec.ts/orchestration-score.png`
  - `apps/web/tests/__screenshots__/chromium/chat.spec.ts/orchestration-comparison-mobile.png`

## 安全与敏感信息检查

- `.env` 存在但由 `.gitignore` 命中，Git 跟踪数量为 0；检查过程没有读取其内容。
- remote 数量为 0；`19bf7ab..HEAD` 没有新增 `data/tmp/tmp_score_review`、工作簿、env、私钥或凭据文件。
- Git diff 中真实 Key 模式、私钥头、个人绝对路径命中均为 0；仓库唯一相似命中是既有脱敏安全测试 sentinel。
- 前端 `dist` 中 `DIFY_API_KEY`、`DIFY_TOOL_API_TOKEN`、`TRANAI_API_KEY`、真实 Key 形态、`<think>`、Provider raw-output sentinel 命中均为 0。
- Tool API 拒绝浏览器 Origin，不返回 CORS header；token 缺失/错误/复用 Dify Key、缺失/非法 Content-Length、请求超限和未知 capability 均有回归。
- OpenAPI `components.securitySchemes.DifyToolBearer` 为 HTTP Bearer，七个 `/api/v1/dify-tools/*` POST 操作均带相同 security 声明；生成 TypeScript 漂移门禁通过。
- 未使用真实工作簿正文、Provider 原始 node/tool outputs 或模型思维过程生成 fixture、日志、截图和前端内容。

## 实现自查

- [x] 完整审查 `19bf7ab..HEAD`，没有修改 TASK-DEMO-002 历史证据或外部 Dify 状态。
- [x] 新 profile 只有一处语义理解边界，后端不再预分类；确定性业务事实仍只在 BusinessCapabilityGateway 边界后实现。
- [x] `assistant_payload` 不是 Citation，`evidenceRefs` 不是 Citation，`node_finished` 不是 Citation。
- [x] Provider 伪造、跨会话 resultRef、重复 workflow output 和错误绑定均在助手消息保存前失败。
- [x] 成功业务意图不能切换到 text 绕过结果；旧轮次、错 query intent/capability、错双层状态均返回脱敏 502，且只保存用户消息。
- [x] 旧 `basic_qa/dify_test` 不接受任何编排 `assistantPayload`，零引用 success 无法借不存在的 resultRef 绕过 Citation 门禁。
- [x] clarification/insufficient/failed 的 Payload、Tool Result、Snapshot 和 Web 消费端使用同一状态矩阵；澄清快照不能携带 evidenceRefs，非展示状态无法携带或加载分数、对比、质量及报告结果。
- [x] 带 resultRef 的 Provider 自由文本和限制说明不会进入消息或 Web；公开正文由当前已绑定的后端快照生成，分数正文与结果卡无法分叉。
- [x] Gateway 失败不再形成“解析/路由已完成”的错误审计记录；Tool API 的运行时鉴权与 OpenAPI 安全契约一致。
- [x] Web 结果视图只消费生成 DTO 和类型化 result endpoint，不解析任意 HTML/Markdown，不执行 Provider 数据。
- [x] Fake 数据在 API、UI 和截图中均明确为 synthetic，不宣称真实公式、权重、阈值或正式评分。

## 已知限制

- Dify 服务端无法调用 `127.0.0.1`；真实工具编排仍需要企业网络可达的 HTTPS FastAPI 地址、独立 Bearer 鉴权和网络策略配置。
- 本任务没有登录、修改或发布真实 Dify Chatflow，没有执行真实 Dify smoke，因此只证明离线契约桥接和 Fake 纵向切片。
- BusinessResultRepository/InMemoryConversationRepository 都是单进程内存实现，重启即清空，不能用于跨进程恢复或生产会话。
- synthetic 83 只是组件 fixture，不包含公式、权重或真实评分逻辑；工作簿解析、质量规则、批准公式与唯一确定性评分引擎仍是后续任务。
- 前端主 chunk 构建通过但仍有大于 500 kB warning；产品化拆包不在本任务最小纵向切片范围。
- 旧 Demo 控制台视觉和占位导航仍保留；完整产品化信息架构与视觉重设计不在本任务范围。

## 风险和回滚结果

- 新 profile 默认关闭；关闭 `DIFY_ORCHESTRATION_ENABLED` 或切回 `DIFY_PROVIDER=fake` 即恢复原路径。
- 本任务无数据库 schema、迁移或外部状态写入，回滚可按提交逆序撤销 `2c9f019`、`6a62989`，不影响 TASK-DEMO-002 历史。
- 本轮 Review 修复只收紧契约、结果绑定、事件审计与 OpenAPI 鉴权声明，可按最新独立修复提交整体撤销；未写入数据库或外部 Dify 状态。

## 独立 Review 结果

- 最新修复 Review 范围：`67b60d3..607715a`；任务完整范围：`19bf7ab..607715a`。
- 结论通过：P0/P1/P2 均无新增 finding；唯一不阻塞 P3 为 bundle 大小记录漂移，已在本次文档修订中关闭。
- 后端 pytest `131/131`、Ruff、mypy 通过；前端 OpenAPI 契约、lint、build、Vitest `19/19` 通过；强制自启动 Playwright `7/7` 通过；原随机失败用例独立重复 `20/20` 通过。
- 独立对抗确认：Provider 伪造 99 分时，API、消息仓库和 Web 只展示当前后端快照的 83/100；四类正文均由 BusinessResultSnapshot 生成；通过 `model_construct` 注入澄清证据仍被仓库拒绝。
- 浏览器三档布局无横向溢出，控制台无 warning/error；Review 未读取 `.env`、未调用真实 Dify、未发现凭据泄露，也未修改代码。

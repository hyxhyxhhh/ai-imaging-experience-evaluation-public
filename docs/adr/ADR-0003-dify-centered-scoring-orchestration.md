# ADR-0003 Dify 中心化自然语言编排与唯一确定性评分引擎

状态：accepted
日期：2026-08-05

## 背景

当前 WebDemo 在 FastAPI 内先调用 `ModelGateway` 生成 `ParsedQuery`，再把问题交给 Dify；Dify Chatflow 只执行知识检索、一次大模型回答和直接回复。这个链路适合 M0 基础问答，但不适合用户围绕一整份测试工作簿连续提出“这次结果怎么样”“与竞品相比哪些项差距最大”“为什么扣分”“把异常项列出来”等自然语言问题。

对受控测试工作簿的画像表明，正式链路同时包含页面/会话上下文、TestRun、机型与竞品、PreCapture/Capture 阶段、KEP/KEI/指标、质量状态、规则版本和大量确定性公式。Dify 企业 Chatflow 已确认可提供 LLM、知识检索、参数提取、条件分支、代码、HTTP 请求、变量聚合、会话变量和 `workflow_finished.data.outputs`。但是 Dify 知识库不等于业务事实库，向量检索也不能替代工作簿解析、字段映射、质量校验和正式评分。

## 决策

1. 在后续受控“正式编排演练”链路中，Dify 是自然语言编排中心。Web 将用户原始问题与仅含受控引用的页面上下文交给 FastAPI，FastAPI 不再在 Dify 之前调用第二个大模型做意图解析；Dify 内只进行一次结构化语义解析，产生版本化 `QueryPlan`，经确定性校验后进入条件分支。
2. Dify 负责意图理解、追问、流程路由、知识检索、上下文变量和最终自然语言解释。FastAPI 负责身份/会话映射、TestRun 与结果数据访问、工作簿解析、字段映射、单位换算、质量校验、确定性评分、结果快照和审计。PostgreSQL/Storage 仍是业务事实源，Dify Dataset 只承载规则与解释性知识。
3. 系统只允许一个正式确定性评分引擎。Dify `Code` 节点只校验、规范化和拼装参数，不复制评分公式，不生成正式分数；所有正式分数、权重、公式选择和质量阻断均由 FastAPI 领域能力按明确规则版本计算。
4. 清洗后的同一权威规则源应同时产出：面向 Dify 检索的人类可读规则卡，以及面向确定性引擎的机器可执行规则注册表。两者必须共享 `rule_id`、`rule_version`、状态、KEP/KEI/指标标识和来源定位，禁止形成两套独立人工维护的规则事实源。
5. Dify 调用版本化、白名单化的 FastAPI 业务工具。工具返回 `resultRef`、摘要事实、有限预览、证据引用、上下文更新和建议 `uiView`；最多返回 20 行预览。完整结构化结果由 Web 使用 `resultRef` 再向 FastAPI 查询，不经 LLM 转写。
6. Dify 最终可见回答保持自然语言；结构化展示指令只允许从 `workflow_finished.data.outputs.assistant_payload` 读取，并按 `assistant-payload.v1` 严格校验。任意节点的 inputs、process data 或其他 outputs 不得透传给 Web，也不得被解释为知识引用。
7. 知识引用继续只来自 `message_end.metadata.retriever_resources`，必要时使用 ADR-0002 规定的精确历史消息兜底。业务结果证据使用单独的 `evidenceRefs`/`resultRef` 契约，不能伪装成 Dify Citation。
8. Dify `user` 必须从本地会话派生为稳定、不含个人信息的 opaque ID，不再对所有会话固定为 `web-demo-demo-user`。会话变量只保存 activeRun、subject、comparison、scoreResult、selectedView、pendingUpload 和 ruleVersion 等引用，不保存整份工作簿或敏感正文。
9. 真实 Dify 流程在对应 FastAPI 工具端点、调用地址、鉴权和契约测试就绪前不得发布为可用评分流程。允许先以 Mock/Fake 完成离线契约回归，但不得把假工具响应作为真实联调或正式评分证据。
10. 每次编排请求由 FastAPI 生成不可由前端覆盖的 `turnRef`。Dify inputs、业务工具请求/返回、后端结果快照与最终 `assistant_payload` 必须回显同一值；结果快照还必须绑定来源 capability 与 query intent。只校验会话所有权不足以证明结果属于当前请求，旧轮次或错能力结果必须在保存助手消息前拒绝。
11. `assistant_payload` 使用显式意图—状态—视图—结果矩阵：计分、对比、质量、运行和报告类 `ok` 结果必须绑定当前类型化结果；无 `resultRef` 的知识类 `ok` 回答必须具有受控 Dify Citation；`clarification_required` 只能绑定 `text + ClarificationData`，`insufficient/failed` 禁止携带 `resultRef`、业务结果视图、结果事实或上下文更新。相同矩阵同时应用于 AssistantPayload、BusinessCapabilityResult 和 BusinessResultSnapshot；Web 对非展示状态不得加载结果。
12. 编排 payload 只能出现在受控编排 profile。旧 `basic_qa/dify_test` 路径必须拒绝任何 `assistantPayload`，且其 `success` 独立要求受控 Citation，不能借用全局兼容字段绕过基础问答的引用门禁。Tool API 的运行时 Bearer 鉴权必须同步声明在 OpenAPI，供 Dify 导入与生成客户端正确识别。
13. 一旦 `assistant_payload` 绑定业务结果快照，Dify 的自由文本 `answer/limitations` 不再具有公开展示权；FastAPI 必须从同一已验证 `BusinessResultSnapshot` 生成自然语言正文和受控限制。这样 Web 的正文与结构化卡片只能来自同一后端事实，避免 LLM 伪造或篡改分数。无业务结果引用的知识回答仍可使用 Dify 文本，但必须通过 Citation 门禁。`clarification_required` 快照不得携带 `evidenceRefs`。

## QueryPlan 边界

`query-plan.v1` 至少覆盖：

- 意图：`general_qa`、`rule_query`、`run_analyze`、`run_status`、`score_overview`、`score_detail`、`comparison`、`score_explain`、`data_quality`、`report_draft`；
- TestRun 引用、主体/竞品、阶段、负载状态、KEP/KEI/指标、筛选/排序和展示偏好；
- `ambiguities` 与 `missingFields`，供确定性校验决定直接执行还是追问。

LLM 只能从用户语言和上下文提取上述字段，不能填写分数、权重、阈值、公式值或不存在的业务 ID。实体名称到正式 ID 的解析必须由后端基于当前 TestRun 和规则注册表完成。

## FastAPI 业务工具边界

规划中的稳定能力为：

- `context_read`：读取当前会话可访问的 activeRun、主体、规则版本和结果引用；
- `run_analyze`：触发或查询 TestRun 的确定性解析与质量检查；
- `score_query`：查询评分总览或明细，不现场让 LLM 计算；
- `comparison_query`：查询同 TestRun/规则版本下的主体或竞品对比；
- `score_explain`：返回已计算分数的事实、命中规则和证据引用；
- `quality_query`：返回阻断、警告、缺失项和来源定位；
- `report_facts`：生成报告草稿所需的受控事实包，不执行审批或发布。

工具名表示领域能力，不要求在一个开发任务中一次性全部实现。每项能力必须先有 Pydantic/OpenAPI 契约、Fake 回归和错误语义，再接真实实现。

## 影响

- 当前 `ModelGateway -> ParsedQuery -> AgentRouter/basic_qa` 路径继续服务已验收的 M0/Fake 回归；新的受控编排 profile 建立后，再逐步迁移，不做无回滚切换。
- `DifyApiAdapter` 需要在保持 SSE、引用、限长、会话一致性和脱敏边界的同时，白名单解析 `assistant_payload`。
- Web 需要把“答案文本”和“确定性结果视图”分开：文本由 Dify 解释，图表/表格/分数卡的数据来自 FastAPI 结果 API。
- Dify HTTP 节点能否调用 FastAPI 取决于企业网络可达地址与服务端鉴权；本机 `127.0.0.1` 不能作为 Dify 后端调用地址，这是发布前外部门禁。
- 本决策不批准任何具体 KEP/KEI、公式、权重、阈值、准出线、MP Block 或正式报告发布。

## 被否决的替代方案

- 在 FastAPI 和 Dify 各做一次自然语言分类：增加成本、延迟和分支漂移，且难以解释两次判断冲突。
- 把所有工作簿与评分逻辑塞进 Dify Code 节点：难以测试、版本化、复算和审计，并会复制公式事实源。
- 让 LLM 从知识库公式直接算正式分数：检索可能缺失或冲突，无法保证确定性和复算一致性。
- 让 Dify 输出任意 JSON 直接驱动前端：扩大 Provider 输出信任边界，前端难以保持类型和兼容性。
- 只返回纯文本：无法达到正式演示所需的分数卡、对比图、异常表和可追溯详情体验。

# TASK-011D 三源检索与智能分析回答升级

状态：review（Round 2 代码最新增量独立 Review 已通过，P0-P3 均为 0；真实 PostgreSQL/Dataset/公网 Provider/未发布 Chatflow 受控联调门禁仍 open；禁止启动 Round 3）
日期：2026-08-14
实施起点：`codex/task-011a-feishu-mvp` 当前已验证提交
建议实施分支：`codex/task-011d-intelligent-answering`
方案 ADR：`ADR-0011-three-source-intelligent-answering`

## 目标

把现有“知识片段解释器”升级为可在 Web 与飞书中使用的影像体验智能顾问。每个实质问答轮次固定并行查询已有确定分数数据库、正式知识库和公开网络；模型综合全部相关证据形成自然、直接、具有判断和引导能力的回答。模糊问题先提供宏观框架，专业问题优先直答，来源冲突时展示差异并给出模型判断。

## 范围

- 冻结版本化三源查询、来源、冲突、统一回答和建议追问契约；
- 新增 PostgreSQL 已有确定 ScoreResult/相关事实的只读检索 capability；
- 使用当前 tenant、Conversation、用户映射和可见范围查询，不新增第二业务事实库；
- 新增可替换 `ExternalSearchGateway`，默认 Fake/离线，真实联网只由显式 profile 启用；
- 每个问答轮次无条件发起外部搜索尝试，不设置“是否需要联网”判断节点；
- Dify 正式 Dataset 检索与数据库、外部搜索并行执行；
- 规范化、去重并汇聚三类来源，保留来源类型、标题、摘要、时间、定位信息和状态；
- 模型自适应采用专业直答、深度分析或宏观导览，不使用固定五段式；
- 允许模型对已有确定结果和多来源信息进行综合、比较、推断、提出假设与建议；
- 零知识命中时仍基于数据库、网络和模型专业能力回答；三路均无有效结果时仍给出问题地图和调查建议；
- Web 与飞书展示 AI 结论、确定结果摘要、内部引用、网络链接、冲突和建议追问；
- 保留完整相关结果集合的可审计引用；模型上下文采用明确上限和截断标记；
- 记录每路耗时、命中数、失败状态、模型版本、回答模式和最终引用，不记录私有思维链；
- 保留 TASK-011A profile 为可执行回滚路径。

## 非范围

- 不让模型写入或改动已有确定分数、公式、权重、阈值和报告事实；
- 不把模型自由文本保存为新的正式 ScoreResult；
- 不创建第二套 Web/飞书会话、权限或评分逻辑；
- 不在仓库保存真实搜索、Dify、飞书或数据库凭据；
- 第一轮不直接发布企业 Dify，不修改线上知识库内容；先完成仓库契约、Fake、测试与可审查蓝图。

## 目标编排

```text
用户问题 + formal conversation context
  → query-plan/回答偏好
  → 并行：确定结果只读检索 | Dify Dataset 检索 | 外部网络搜索
  → 可选：现有正式业务工具
  → 来源规范化、去重、冲突识别、上下文预算
  → 影像体验智能顾问 LLM
  → 统一回答契约
  → PostgreSQL 会话事实
  → Web / 飞书同源投影
```

## 核心契约要求

### 三源状态

每路必须输出 `attempted/status/latencyMs/matchCount/truncated/items`。外部搜索在每个问答轮次 `attempted=true`；超时、失败或未配置不得伪装成成功，也不得取消数据库与知识库结果。

### 来源项

来源类型至少包含：

- `confirmed_result`：PostgreSQL 已有确定结果；
- `approved_knowledge`：正式 Dify Dataset；
- `public_web`：公开网络；
- `formal_tool_result`：本轮正式业务工具结果。

模型可见内容必须是有界规范化证据，不直接接收数据库内部对象、Provider 原始响应或完整网页。完整相关结果由服务端保存结果引用并支持分页读取。

### AI 回答

统一输出至少包含：

- 自然语言主回答；
- 本轮回答模式；
- 模型判断摘要与置信说明；
- 三路状态始终存在；每路 Citation 允许 `0..N`，只引用本轮实际采用的证据；
- 明确冲突；
- 0 至 3 个与当前上下文相关的下一步问题或行动。

主回答不强制固定 Markdown 标题。专业直答首段必须回答核心问题；宏观导览必须提供问题地图和多个可深入方向；不得只复述命中片段。

## 分轮实施

### Round 1：仓库契约与离线纵向切片

- 新契约、Schema、Pydantic 模型和 migration（如确有持久化字段需要）；
- PostgreSQL 确定结果只读检索；
- FakeKnowledge/FakeExternalSearch/FakeModel 三源并行协调器；
- 统一证据预算、去重、冲突和回答契约；
- Web/飞书同源 projection 的离线测试；
- Dify 目标蓝图与新智能顾问 Prompt artifact，但不发布线上草稿；
- 现有 TASK-011A、AG23、幂等、权限和回滚回归全部通过。

#### Round 1 冻结实现契约（2026-08-14）

- 新增 `intelligent-answer-query.v1`、`source-retrieval-result.v1`、
  `intelligent-advisor-answer.v1`、`intelligent-advisor-turn.v1` 与
  `intelligent-advisor-projection.v1`；TASK-011A 的 `query-plan.v1`、
  `formal-chat-output.v1` 和已发布蓝图不原位放宽。
- 三个必查 source slot 固定为 `confirmed_result/approved_knowledge/public_web`，均输出
  `attempted/status/latencyMs/matchCount/truncated/items/collectionRef`；外部搜索即使未配置、超时或失败也必须
  `attempted=true`。`formal_tool_result` 只作为本轮可选第四类证据，不替代三源必查。
- PostgreSQL adapter 只查询当前 tenant、owner、Conversation 与有效 scope 可见的既有
  `scoring_results`；首轮以明确硬上限和 SQL `LIMIT` 有界构建有效相关集合，后续页只按服务端 snapshot 中的
  当前页 ID 有界读取并重新验权；不调用评分构建/保存入口，不更新、重算或复制结果。
- 模型只接收独立 `advisor-model-input.v1` 中预算后的 evidence ID、title、summary、受控 claims、必要三路状态和
  与上下文证据一致的冲突；不得接收 locator、URL、sourceRef、fingerprint、cursor、collectionRef、resultRef、
  Provider ID、ORM、Provider raw、网页正文或私有推理。完整命中数、截断标记和稳定 collection ref 只由服务端
  保留；模型上下文按每源公平保底后再按统一 byte/item budget 选择，未进入上下文的结果不得被伪装成无命中。
- 去重使用规范化来源定位与内容 fingerprint；冲突只在不同证据对同一规范化 claim 给出不同值时生成候选，
  最终回答必须保留双方证据并给出公开 judgement/rationale，不保存私有思维链。
- 回答 mode 固定为 `professional_direct/deep_analysis/macro_guide/executive_brief`，支持用户显式偏好；
  `auto` 由模型选择。主回答是自然文本而非固定标题数组；宏观导览必须至少提供两个方向，下一步为 0..3 项。
- Web 与飞书 projection 必须从同一个已校验 turn snapshot 生成，并携带相同 turn、snapshot digest、主回答、
  引用、冲突、结果 ref 与三源状态；通道不得再次调用模型或改写业务数字。
- PostgreSQL 已确认结果集合由 tenant/user/scopes/turn/Conversation/subjects 绑定的 HMAC cursor 与服务端
  snapshot collection 分页。初始候选最多读取 `10,000 + 1` 行，超过上限明确拒绝；内存 Round-1 store 最多
  256 个 collection、每个 10,000 个条目、TTL 900 秒。后续页只读取 `page_size` 个 snapshot ID 并重新验权；
  游标篡改、跨权限、snapshot 缺失/过期或页内结果失效均 fail closed。没有显式上位 supersession/expiry 事实时
  不推断旧批次失效，所有仍能通过既有权威校验的相关批次均保留。
- Round 1 使用 FakeKnowledge/FakeExternalSearch/FakeAdvisorModel、内存 turn store 和默认 synthetic Dataset
  sentinel；仅当配置参数为 `None` 时启用 sentinel，显式配置必须且只能包含一个 Dataset ID，空集合或多 ID 拒绝。
  真实 Dataset 标识只能由显式受控配置注入。Round 1 不接真实 Dify/外网/飞书、不读取
  profile、不写正式会话链。无需新增 migration；真实 Chatflow 与 PostgreSQL turn 持久化接线保留给后续受控轮次。

### Round 2：真实 Dify 草稿与联网 Provider 联调

- 由 Review/规划对话受控选择或配置真实外部搜索 Provider；
- 写入未发布 Dify 草稿并完成节点级、Chatflow API 和 formal adapter 验证；
- 用显式 profile 验证每轮外部搜索 attempted、三源并行和失败降级；
- 不在 Round 1 证据和独立 Review 通过前发布。

#### Round 2 冻结实现契约（2026-08-14）

- 实施基线固定为 `843f0924283c78c0d7deaa81052b8862aa6dfbb7`。本轮只接线 TASK-011D，
  不创建或修改 TASK-011B/TASK-011E，不发布 Dify/飞书，也不启动 Round 3。
- 正式 profile 必须显式 opt-in，并同时配置 PostgreSQL、且仅一个正式 Dataset、公开网络 Provider、
  无跨轮 memory 的未发布 advisor Chatflow 和单 worker collection-store 模式。任一配置缺失、空值、
  Dataset 多值、非 HTTPS endpoint、worker 数不为 1 或隐式重试/memory 约束不成立时，启动前 fail closed；
  默认/测试 profile 继续使用 Fake 且不得访问网络、读取凭据或外部标识。
- 服务端固定并行启动 `confirmed_result/approved_knowledge/public_web` 三路；每路独立 timeout/失败状态，
  不取消兄弟分支。首次 `knowledge/analysis/formal_operation` 实质轮次的公开网络始终
  `attempted=true`；同一 `turnRef + request hash` 的幂等重放复用已校验 turn，不再次发起网络请求。
- 外部搜索采用版本化 `controlled-public-search-request.v1/response.v1` 适配边界；仅发送服务端净化后的
  query 与其 hash，不发送会话、租户、用户、run/result/UUID、数据库证据、S2/S3、路径、凭据或原始上下文。
  Provider 响应按不可信输入处理，仅接受有界公开 HTTP(S) URL、标题、摘要、时间和受控 claims。
- Dataset retrieval 与 advisor Chatflow 均采用版本化 HTTP 适配边界。Dataset adapter 只接受受控配置中
  唯一 Dataset 的有界 segment 定位；advisor adapter 只发送 `advisor-model-input.v1`，不得发送 locator、
  URL、resultRef、collectionRef、cursor、Provider ID 或完整 `TriSourceEvidence`。上游无论 streaming 或
  non-streaming 都必须最终严格解析为唯一 `advisor-draft.v1`，未知事件、重复终态、截断流、额外字段和
  上游错误统一映射为固定脱敏错误码。已确认的 streaming 可直接用于受控 profile；blocking 只在额外显式
  contract-confirmed 门禁打开后可用于真实 profile，离线 Mock 验证不得冒充真实外层协议确认。
- controlled knowledge 与 public-search response 在 Round 2 均定义为完整的 bounded top-N；
  `totalCount` 必须等于 `items` 数量（每路最多 20），不伪造无法消费的 continuation cursor。
  需要更大集合时必须先冻结真实 Provider 分页契约和服务端 store，不得只增大 `totalCount`。
- 服务端继续以当前 turn 的预算 evidence set exact-bind 模型 evidence/conflict ID，并从授权后的服务端
  locator 重建 Citation、URL、resultRef 与 collectionRef；模型或 Provider 创建的未知/跨轮引用一律拒绝。
- 完整规范化冲突集合在 `TriSourceEvidence` 中最多保留 50 项；只把其中 evidence refs 全部进入当前模型上下文的
  冲突按服务端规范顺序取前 20 项送入模型。`AdvisorModelInput`、最终 Answer/Projection 与持久 turn 必须携带并
  exact-bind 同一组 `total/included/omitted/truncated/reason` 预算元数据；21..50 项合法完整集合不得让轮次不可完成，
  也不得把省略量伪装成零冲突。超过 50 个候选固定拒绝，不在本轮合成另一层不可重建的截断集合。
- Dify streaming 只接受唯一成功 `workflow_finished`：`data.status` 必须为 `succeeded`，可选 `data.error` 缺省、
  `null` 或空串均表示无错误，非空错误或其它状态拒绝。`message_end` 的 canonical message ID 可由 `id` 或
  `message_id` 提供，至少出现一个；二者同时出现时必须相等，并与所有事件中的 task/workflow/conversation/message
  标识 exact-bind。任何 `message_replace`、重复/截断终态或 trace 漂移继续 fail closed，不 fallback、不 retry。
- 正式客户端继续使用现有版本化 `/api/v1` message-command 协议：`FormalSendMessageRequest` 提交后
  返回 `MessageCommandAcceptedResponse`，`MessageCommandStatusResponse` 给出唯一终态，
  `FormalPublicEvent` SSE 只流式传递可回放的 lifecycle/progress 事件；成功终态后通过正式 messages API
  读取唯一 `message.v1/assistant_answer` 中的 `intelligent-advisor-projection.v1`。SSE 不夹带另一份
  projection，JSON 与 lifecycle 都来自同一持久化 command/turn。任何公开响应不得包含 Provider 原文、
  外部 ID、凭据、私有工具正文、system prompt、agent thought 或隐藏 chain-of-thought。
- collection snapshot store 作为应用资源显式注入所有 PostgreSQL gateway，turn/preparation 与 collection 均有
  TTL/LRU 上限，并保留 HMAC/页级重新验权和 store-miss fail-closed。Round 2 支持边界固定为单进程
  单 worker；启动器显式传 `workers=1`，运行时还必须持有唯一 PostgreSQL advisory lock，任何第二个
  worker 在 Provider 调用前拒绝。未来多 worker 必须先实现共享 Redis store，
  不得静默回退为每 gateway 私有 store 或在 snapshot 丢失后重跑 selector。
- 真实验证只允许显式受控 profile；验收 artifact 仅保存 synthetic case ID、固定状态/错误码、hash、计数、
  延迟和 query-plan 结论，不保存真实查询、网页/知识片段/消息正文、Dataset/Application/Message 外部 ID 或
  凭据。PostgreSQL 路径只读，不调用评分构建、保存、重算或知识库写入入口。

2026-08-14 经项目负责人明确授权，Review/规划对话已创建与既有正式 Chatflow 隔离的未发布 Chatflow 草稿，并完成
安全脚手架：关闭跨轮记忆和隐式节点重试，写入三源证据、公开决策说明、提示注入拒绝与隐藏思维链边界，启用并
绑定仓库 `advisor-draft.v1` 结构化输出 Schema。既有已发布 Chatflow 未修改，草稿未发布。该动作仅表示 Round 2
外部安全准备，不表示真实联调完成：三路代码、adapter/profile、server exact-bind/rebuild 与正式 API 已完成独立
Review，但真实 PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、Chatflow streaming/formal lifecycle、同一
幂等键重放和回滚证据仍须由受控 Review 环境验证后才能关闭 Round 2 外部门禁。
不得把草稿页面状态作为仓库实现或验收证据，不记录或输出凭据、外部 ID、Prompt 正文、消息正文或网页正文。

### Round 3：飞书/Web A/B、发布与回滚演练

- 使用领导真实问题和金标问题集做旧版/新版盲测；
- 验证专业直答、模糊导览、深度分析、数据库结果、知识引用、网页来源、冲突和零命中；
- 发布后完成飞书单聊、群聊与 Web E2E；
- 执行一次回滚到 TASK-011A 的演练。

## 验收矩阵

| ID | 场景 | 必须结果 |
|---|---|---|
| B1 | 明确专业问题 | 首段直接回答，不强制五段式，给出相关三源依据 |
| B2 | 模糊问题 | 先给宏观问题地图，提供至少 2 个可深入方向，不只追问 |
| B3 | 已有确定分数 | 返回所有相关确定结果的有界集合/摘要和完整结果引用，AI 给出比较判断 |
| B4 | 知识库命中 | 保留正式 Dataset Citation，回答包含跨片段综合而非逐条复述 |
| B5 | 知识库零命中 | 仍结合确定结果、网络和专业分析回答，并说明各路状态 |
| B6 | 每轮联网 | 每个问答轮次外部搜索 `attempted=true`，成功时包含可打开来源与检索时间 |
| B7 | 外网失败 | 数据库/知识库回答继续完成，明确网络来源不可用，不产生伪来源 |
| B8 | 来源冲突 | 同时展示冲突依据、AI 判断及理由，不静默覆盖候选结论 |
| B9 | 专业/探索偏好 | “直接回答/详细分析/帮我梳理/领导版本”可控制表达方式 |
| B10 | 正式业务工具 | 现有确定结果不被模型或网络改写；工具结果与三源背景可共同解释 |
| B11 | 同源通道 | Web 与飞书同一 turn 的回答、来源和结果引用来自同一 PostgreSQL 事实 |
| B12 | 回滚 | 关闭新 profile 后 TASK-011A 旧回答链恢复，现有事实不丢失 |

## 必测问题集

- 10 条明确标准/指标/分数问题；
- 10 条“为什么/怎么看/如何改进”分析问题；
- 10 条没有明确对象的模糊问题；
- 5 条数据库多结果或批次差异问题；
- 5 条内部知识与网络资料冲突问题；
- 5 条知识零命中但网络有结果问题；
- 5 条外网超时/失败/空结果问题；
- 现有 TASK-005B 28 条金标、TASK-011A 单聊/群聊/AG23/幂等回归。

## 质量门禁

- `uv run ruff check .`
- `uv run mypy src`
- `uv run pytest`
- `pnpm --dir apps/web lint`
- `pnpm --dir apps/web test`
- `pnpm --dir apps/web build`
- 默认测试不得访问真实 Dify、飞书或互联网；真实联调必须显式 profile；
- 记录每条验收用例的 synthetic 输入、回答模式、三源状态、引用数量、耗时和结果；不得保存任何真实消息正文。

## Round 1 开发实施提示词

```text
你是 TASK-011D Round 1 的开发实施角色，使用 gpt-5.6-sol、xhigh。开始前完整读取 AGENTS.md、
docs/plans/CODEX_TRANSITION_ADDENDUM.md、docs/plans/MASTER_PLAN.md、
docs/plans/DECISION_LOG.md、docs/adr/ADR-0011-three-source-intelligent-answering.md、
docs/tasks/TASK-011A.md、docs/tasks/TASK-011D.md，以及当前 TASK-011A 完整实现和测试。

从当前 codex/task-011a-feishu-mvp 已验证提交创建并切换到独立分支
codex/task-011d-intelligent-answering。只实现 TASK-011D Round 1：版本化三源契约、PostgreSQL 已有确定
结果只读检索、Fake 外部搜索、三源并行协调、证据规范化/预算/去重/冲突、智能顾问回答契约、Web/飞书
同源离线 projection、Dify 目标蓝图和 Prompt artifact。不要修改或发布企业 Dify 页面，不访问真实外网、
飞书或 Dify，不读取或输出任何现有 profile/凭据，不修改知识库内容，不写入或重算已有确定分数。

每个实质问答轮次外部搜索必须无条件 attempted；默认 Fake/离线。回答不得固定为五段式，不得只复述检索
片段；必须支持专业直答、深度分析、宏观导览和显式偏好覆盖。知识零命中不得自动终止回答。已有确定结果
全部进入有界证据集合或服务端摘要，完整集合用 resultRef 分页引用。保留 TASK-011A 和 AG23 全量回归。

先冻结契约和测试，再实现最小纵向切片。完成后运行任务全部门禁，记录命令、退出码和未执行原因；自查完整
diff，提交一个精确 commit，但不要推送、创建 MR、修改线上 Dify 或自行合并。把 commit SHA、diff 摘要、
测试证据和已知限制发回 Review/规划对话等待独立 Review。
```

## Round 1 实施与验证记录（2026-08-14）

- 冻结基线：`752a0f6`；规划来源：`58815c8`；实施分支：`codex/task-011d-intelligent-answering`。最终提交历史
  直接从基线形成干净 TASK-011D 变更，旧 `TASK-011B` 在最终树及范围内均保持 public-S1 bootstrap 原文，
  Git blob SHA-1 为 `de50a02bc99727eea425d0d5e23feadcbe40da28`。
- 已实现九个版本化 Schema（含 `external-search-request.v1`、`advisor-model-input.v1`、`advisor-draft.v1` 和
  `evidence-collection-page.v1`）、三路独立 timeout 的真实并发协调器、当前 turn/tenant/权限绑定的 evidence ID、
  可消费的 PostgreSQL 有界 snapshot collection 分页、模型上下文预算、去重与跨源冲突、服务端 Citation 重建、canonical
  snapshot 校验、Web/飞书同 snapshot 投影、默认离线 Fake Provider、PostgreSQL 只读确定结果 selector，
  以及未发布 Dify 目标蓝图和 Prompt artifact。未新增 migration。
- 出站搜索只接收确定性净化后的当前问题；UUID、tenant/user/run/result 标记、数据库证据标记、S2/S3、
  凭据、URL、绝对/UNC 路径、控制字符和 prompt-injection 标记均拒绝。拒绝仍记录 public web
  `attempted=true/failed`，审计只保存 turn hash 与固定错误码，不保存原问题。
- Dify/web 候选按不可信数据处理，title/summary 和 claim key/value/unit 均执行确定性注入过滤；知识来源必须
  匹配注入的 singleton Dataset allowlist，默认只允许 synthetic sentinel，不在新运行时代码中固化真实外部 ID。模型只
  接收独立的 locator-free 预算输入并只能返回本轮 evidence ID；未知/跨轮 ID 及模型文本中创造的 URL、
  resultRef 或 collectionRef 均拒绝。最终 locator、Citation、resultRef 与外链由服务端从已验证证据重建。
- 50 条验收 artifact 各自包含可执行 synthetic fixture、绑定完整 fixture 的 SHA-256、预期 mode、三路状态、
  Citation 数量、耗时上限与结果；测试逐条实际执行 coordinator。artifact 不保存任何真实消息正文，
  `tests/fixtures/intelligent_answering/task011d-round1-cases.json` SHA-256 为
  `ce82fa8b7f74229b93dcc6ee96a815f32db48cb0f65e4264486b5564f8e32af8`。

### 独立 Review finding 关闭映射

| Finding | 修复 | 复验证据 |
|---|---|---|
| P1-1 | PostgreSQL 首轮 bounded snapshot collection、HMAC cursor 与 collectionRef 绑定 tenant/user/scopes/turn；后续页只读取 snapshot 当前页并重新验权，篡改/跨权限拒绝 | `test_collection_recovers_valid_rows_after_dense_filters_with_stable_metadata` 验证 `page_size=1` 两页恢复、密集过滤、有界 SQL LIMIT、稳定 total/snapshot 与页级重验权 |
| P1-2 | `AdvisorModel.generate()` 只接收 locator-free `AdvisorModelInput`；仅含预算证据和一致冲突；全部 claim 字段过滤 | `test_model_receives_only_budgeted_locator_free_input`、`test_untrusted_claim_key_value_and_unit_are_filtered`、Schema 字段白名单测试 |
| P1-3 | 删除无依据的 semantic supersession 推断；保留不同 run/batch 的全部有效可见结果 | 同一分页用例使用两个真实有效 `BaseTierResultV1` 的 CN5C 第 1/2 轮并恢复二者 |
| P1-4 | 50 个互不相同的 synthetic query 进入 coordinator、模型输入与 Fake 外搜；fixture hash 绑定实际输入，明确标准/指标/分数短问优先直答 | `test_intelligent_answering_case_matrix.py` 逐例断言 mode、三路状态/attempted、逐源 Citation、latency、result，并断言 50 个执行输入和净化输入均唯一 |
| P1-5 | turn 反序列化重算 canonical snapshot，exact-bind model context、Citation、conflict、source state；projection refs 只能由 Citation 派生 | `test_turn_and_projection_deserialization_rejects_tampering` 覆盖零 snapshot、偷换 context/citation/state 与 forged resultRef |
| P1-6 | UUID 拒绝扩为任意版本/nil/嵌入文本；拒绝 Windows 双斜杠、正斜杠、UNC、POSIX 与 URI 绝对路径 | `test_external_search_query_rejects_sensitive_or_unbounded_input` 定向参数化反例与脱敏审计测试 |
| P2-1 | exporter 补齐全部引用 Schema；可选业务工具改为 router → 互斥 bypass/tool → join | `test_blueprint_freezes_parallel_and_untrusted_evidence_boundaries` 与 artifact 引用可解析测试 |
| P2-2 | 新运行时 `None` 默认 synthetic Dataset sentinel；显式配置严格要求一个 ID，空集合/多 ID 拒绝；真实值只允许受控配置注入 | `test_coordinator_rejects_zero_or_multiple_explicit_dataset_ids`、未批准 provenance 拒绝与 artifact 凭据/真实值扫描测试 |
| P2-3 | 最终历史从 `752a0f6` 直接形成 TASK-011D 提交；旧 TASK-011B 不变；契约明确三路状态必有、每路 Citation `0..N` | `git diff 752a0f6 -- docs/tasks/TASK-011B.md` 为空；最终提交前后 blob 校验 |

### 二次复审精确 finding 关闭映射

| Finding | 修复 | 复验证据 |
|---|---|---|
| P1-1 | 有效相关集合只在首轮按 `max_collection_size + 1` 有界读取和批量权威校验，exact total 与 canonical snapshot 存入 TTL/LRU collection store；后续页仅按 snapshot 当前页 ID 读取、重验权并保持 total/snapshot 不变。所有相关 SELECT 均有 LIMIT，超硬上限、store 缺失/过期、游标篡改、跨权限和页内失效均拒绝；当前完整 authority context 只加载一次，再逐结果独立筛选，失效 subject 不连带丢弃同批合法结果 | `test_collection_recovers_valid_rows_after_dense_filters_with_stable_metadata`、`test_gateway_statement_and_batch_counts_do_not_scale_with_row_count`、`test_initial_collection_over_hard_bound_is_rejected_before_validation`、`test_batch_validation_has_fixed_bounded_selects_for_one_and_many_rows`、`test_batch_validation_keeps_current_result_when_peer_subject_is_stale` |
| P1-2 | 将 7 个 template 重复变体替换为 50 个显式唯一 synthetic query，严格覆盖 `10+10+10+5+5+5+5`；每个 query 实际进入 coordinator、模型输入和 Fake 外搜，fixture hash 绑定完整输入 | `test_case_matrix_has_50_unique_behavioral_inputs_and_required_coverage` 与 50 项 `test_synthetic_acceptance_case_executes_with_expected_result` 逐条断言 mode、三路状态/attempted、逐源 Citation、latency 和 answered result |
| P2-1 | `approved_dataset_ids is None` 才启用 Round-1 synthetic sentinel；显式配置必须为一个非空、受控 ID，空集合、空 ID 和多 ID 均拒绝 | `test_coordinator_rejects_zero_or_multiple_explicit_dataset_ids` 三组反例及现有单 Dataset provenance 回归 |

### 门禁命令与退出码

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python scripts/export_intelligent_answering_contracts.py` | 0 | Schema、离线蓝图与 50 条 synthetic case matrix 确定性生成 |
| `pytest tests/api/test_intelligent_answering.py tests/api/test_intelligent_answering_case_matrix.py tests/api/test_intelligent_answering_pagination.py tests/contracts/test_intelligent_answering_artifacts.py tests/contracts/test_intelligent_answering_contracts.py tests/database/test_intelligent_answering_repository.py tests/database/test_scoring_repository_batch_validation.py -q` | 0 | 117 passed，3 PostgreSQL profile cases skipped |
| `uv run --frozen --no-sync ruff check --no-cache .` | 0 | All checks passed |
| `uv run --frozen --no-sync mypy src` | 0 | 76 source files，no issues |
| `uv run --frozen --no-sync pytest -q` | 0 | 1324 passed，104 skipped，TASK-011A/AG23 全量回归通过 |
| `pnpm --dir apps/web lint` | 0 | 合约检查与 ESLint 通过 |
| `pnpm --dir apps/web test` | 0 | 6 files / 57 tests passed |
| `pnpm --dir apps/web build` | 0 | TypeScript 与 Vite production build 通过 |

Python 命令通过 `UV_PROJECT_ENVIRONMENT=<verified-task011a-venv>` 复用本机已验证、锁文件一致的 TASK-011A
环境，并以 `PYTHONPATH` 明确指向当前工作树；前端依赖使用 `pnpm --offline --frozen-lockfile` 从本机 store
恢复，下载数为 0。未读取任何 profile 或凭据，未发起真实 Dify、飞书、公开搜索或其它外部服务请求。

### Round 1 已知限制

- 新 PostgreSQL selector 的受控集成用例已提交，但因本轮禁止读取 profile，默认全量门禁中 3 项按既有
  `TASK-003 PostgreSQL profile is not enabled` 规则跳过；纯离线受控 session 已验证两页 snapshot collection、
  权限绑定、多批次保留、密集过滤、固定批量 SQL 和全部 SELECT LIMIT，真实 PostgreSQL 查询计划仍需后续受控
  Review 环境复验。
- Round 1 默认 collection store 是单进程内存 TTL/LRU 实现；store 丢失、过期或跨进程未共享时分页明确
  fail closed，不回退为重新全量读取。多副本正式接线必须注入受控共享 store，不在本轮范围内。
- 当前 `BaseTierResultV1/scoring_results` 没有显式 expiry/supersession 生命周期字段；Round 1 因此不猜测批次
  替代关系，只接受仍可通过既有 owner/scope 与权威来源重建校验的持久化结果。新增正式生命周期语义需单独
  上位契约和 migration，不属于本轮。
- Round 1 使用内存 turn store、FakeKnowledge/FakeExternalSearch/FakeAdvisorModel；未接真实 Dataset、联网
  Provider、正式会话持久化或 Web/飞书 transport。目标 Dify 蓝图仅为仓库 artifact，未写入企业页面、未发布
  且未修改知识库。
- 当前 selector 只复用既有 AG23 `BaseTierResultV1` 权威校验与 limitation；不扩展为完整 KEP/KEI、
  KKEP/NSM 或 MP Block，也不写入、重算或替代任何正式结果。

## Round 2 实施与验证记录（2026-08-14）

- 实施基线为 `843f0924283c78c0d7deaa81052b8862aa6dfbb7`；分支保持
  `codex/task-011d-intelligent-answering`。`TASK-011B` 相对基线无 diff，未创建 `TASK-011E`，未启动 Round 3。
- 新增显式 `task011d_round2` profile；非该 profile 在读取任何 TASK-011D secret 前返回，正式
  profile 严格要求唯一 Dataset、三个受控 HTTPS endpoint、单 worker、三路/Dify/total/lease
  有限 deadline 和显式 memory/retry attestation。空值、多 Dataset、非有限数、deadline 倒挂、
  blocking 未确认或多 worker 均在构建数据库/Provider 之前 fail closed。
- PostgreSQL 正式 adapter 每次调用使用独立 `AsyncSession`，复用同一应用级 collection store；
  运行时 selector 与受控 `EXPLAIN` 验证直接复用同一
  `build_confirmed_result_candidate_select()`，始终绑定 tenant/owner/当前 Conversation 单一 scope/classification
  与硬 `LIMIT`。该路径只读，不调用评分、重算或保存入口。
- knowledge/public-search 使用 provider-neutral 版本化 contract、单 POST、无 redirect/retry、固定脱敏
  错误码、字节/条数/时间上限和响应回绑。两路 response 都是完整 bounded top-N，严格要求
  `totalCount == len(items) <= 20`；URL、segment、claims 按不可信数据验证，不生成假 Provider cursor。
- 服务端先以三个独立 wall-clock timeout 真并发准备 evidence，只将 locator-free
  `AdvisorModelInput` 发给 Dify。Dify streaming/blocking 都只允许一次 POST，整个调用受独立
  wall-clock deadline 限制，不因 drip-feed 越过预算；未知/重复/截断事件、私有推理标记、额外
  output、trace 不一致或无效 Draft 均固定失败。
- Dify 只返回 `advisor-draft.v1`。服务端对本轮签发的 evidence/conflict ID exact-bind，重建带
  `retrievedAt` 的 Citation、URL、resultRef 与 collectionRef；未知/跨轮 ID 映射为
  `ADVISOR_MODEL_OUTPUT_REJECTED`，不被错归类为上游结果未知。主回答从 Draft 到正式持久化统一为
  8,000 字符上限。
- 正式链路复用 `/api/v1` message command/status/messages/lifecycle SSE；最终 projection 只出现在持久化
  `message.v1/assistant_answer`，SSE 不生成第二份回答。Provider trace 只保存在内部 Dify-turn fence；
  advisor 公开消息中连 `providerTrace: null` 键也省略，TASK-011A 旧链的非空 trace 行为保持。
- collection/turn/preparation store 均为同一应用实例拥有的 TTL/LRU 有界资源；完成后立即清理
  preparation。环境 worker 门禁、启动器 `workers=1` 和 PostgreSQL advisory lock 三重限定单
  worker；第二实例在任何 Provider 调用前固定拒绝，store 过期/缺失依然 fail closed。
- 受控 profile verifier 的成功 artifact 只接受每路 `succeeded/empty`，意外
  `failed/timed_out/not_configured` 在 verifier 与 artifact 两层拒绝；同一 synthetic body 与
  idempotency key 必须重放到同一 command/job，第二次 dispatcher 无工作，公开消息与完成事件仍各一份。

### Round 2 独立对抗审查关闭项

| 对抗场景 | 关闭证据 |
|---|---|
| 不存在的 formal request/response/SSE 契约声明 | TASK/蓝图精确映射现有 message command/status/messages/lifecycle SSE，OpenAPI 与前端 client 重生成 |
| Dify 可见 locator 或未预算证据 | Dify 请求字段白名单和 locator/URL/result/provider ID 对抗测试；服务端完成 exact-bind/rebuild |
| 多 scope/高分类结果泄漏到低分类 Conversation | request context 只保留当前 Conversation scope 并校验 clearance；selector 同时绑定 classification |
| knowledge/web 虚假完整集合 | response 强制 `totalCount == len(items)`；`total > items` 反例拒绝，不生成不可消费 cursor |
| source timeout 大于外层导致取消兄弟 | 三路/Dify/total/lease 硬关系与受控延迟测试；NaN/Inf 均拒绝；Dify drip-stream 按 wall-clock 终止 |
| 有效 Draft 与正式 Message 长度不一致 | 8,000/8,001 边界测试，Draft/Answer/Projection/Local/Persisted 共用同一上限 |
| 模型越界被错映射或公开 trace 泄漏 | dispatcher 级固定错误码；projection 单一持久事实；空 trace 键省略且非空 legacy trace 回归通过 |
| 真实来源失败或重复 dispatch 被 verifier 误报通过 | 成功 artifact 只允许 connected `succeeded/empty`；重放绑定相同 command/job/status/events，第二次 dispatcher 必须返回无工作并记录固定 `idempotencyReplayStatus=validated` |

### Round 2 独立 Review remediation（2026-08-14）

| Finding | 代码修复 | 离线复验证据 |
|---|---|---|
| P1-1 Dify streaming 失败/替换/trace 错配可被接受 | 只接受唯一 `workflow_finished` 且 `status=succeeded`、可选 `error` 缺省/null/空串；任意 `message_replace` fail closed；跨所有事件绑定 task、workflow run、workflow definition、conversation 与 message 标识 | `test_dify_streaming_fails_closed_without_retry` 覆盖 failed/stopped/error-with-output、缺 status、非字符串错误、替换事件、passive/终态 trace 错配；成功回归覆盖完整事件序列与官方可选字段/ID alias 形态 |
| P1-2 模型可省略冲突或隐藏冲突双方 Citation | Draft conflict ID 与当前预算 conflict 做 exact-set 绑定，每项 `evidenceRefs` 保持服务端顺序/内容；服务端按 model input 顺序归一并把全部冲突证据确定性补入 Citation；持久 turn 重算 snapshot 也重新验证 exact binding | `test_model_must_return_every_budgeted_conflict`、`test_model_cannot_add_unknown_conflict`、`test_complete_conflict_set_is_normalized_to_server_order`、`test_server_adds_all_conflict_evidence_to_public_citations` 及 canonical snapshot 篡改反例 |
| P1-3 显式回答偏好可被模型改写 | 非 `auto` 严格映射 `direct/detailed/guide/executive` 到四种固定 mode；formal 入口与公开搜索净化共用可选“请”及中英文冒号/空格前缀解析器；持久 turn 再次验证 mode | 四类正确/错误 mode、AUTO 四 mode、礼貌前缀、`领导版本` alias、非开头反例与持久 turn 篡改测试 |
| P1-4 真实 PostgreSQL/Dataset/公网 Provider/Chatflow 联调无证据 | **未关闭的外部验收门禁**。当前实现对话没有可读取的显式受控真实 profile，MockTransport 与无 profile verifier 不作为真实联调证据；任务保持 `review`，禁止进入 Round 3 | `verify_task011d_round2_profile.py` 无 profile 固定退出 2 仅证明 fail closed；代码复审通过后仍须在受控 Review 环境完成下述真实验收 |

P1-4 关闭前必须在显式受控环境完成并只保存脱敏 artifact：真实 selector `EXPLAIN`、唯一正式 Dataset、已批准
公网 Provider、未发布 Chatflow 的真实 streaming 成功事件契约、formal lifecycle，以及相同 idempotency key 的第二次
dispatcher 无工作。artifact 只允许固定状态/错误码、hash、计数、耗时和 query-plan 结论，不得保存真实查询、
网页/知识/消息正文、外部 ID 或凭据。

### Round 2 remediation 增量 Review 关闭项（2026-08-14）

| Finding | 代码修复 | 离线复验证据 |
|---|---|---|
| P1-1 官方合法 streaming 成功事件被误拒绝 | 成功终态允许可选 `error` 缺省/null/空串；message 类事件统一解析 `id/message_id`，双字段不一致、跨事件漂移或 `message_end` 本事件两者都缺失均固定拒绝 | 官方最小成功形态（缺 `error` + id-only `message_end`）、双 alias 不一致、跨事件漂移、missing-both，以及既有 failed/stopped/error/message_replace/单 POST 回归 |
| P1-2 21..50 个有效冲突无法完成 | 完整集合上限 50；当前 context-eligible 集合按规范顺序预算前 20，模型、Answer、Projection 与持久 turn 共用可重算预算元数据和 exact-bound 子集；冲突证据 Citation 仍由服务端补齐且总量不超过 60 | 20/21/50 边界、预算元数据篡改并重算 snapshot、合法 turn 序列化回读、Schema/生成物确定性和 Citation 上限回归 |

上述代码关闭项提交后仍需独立 Review；它们不关闭 P1-4，也不授权进入 Round 3。

### Round 2 门禁命令与退出码

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python scripts/export_intelligent_answering_contracts.py` | 0 | Round 1/2 Schema、机器蓝图与 synthetic matrix 确定性生成；变更 JSON 全部可解析 |
| `python scripts/generate_contract_v1_artifacts.py` | 0 | `message.v1`/advisor projection 持久化 Schema 与 fixture 同步 |
| `python scripts/export_openapi.py` + `pnpm --dir apps/web contracts:generate` | 0 | OpenAPI snapshot 与 TypeScript client 同步 |
| Round 2/契约/分页/正式纵向定向 `pytest` | 0 | 296 passed，4 PostgreSQL profile cases skipped |
| `uv run --frozen --no-sync ruff check --no-cache .` | 0 | All checks passed |
| `uv run --frozen --no-sync mypy src` | 0 | 79 source files，no issues |
| `uv run --frozen --no-sync pytest -q` | 0 | 1478 passed，105 skipped；TASK-011A/AG23 全量回归通过 |
| `pnpm --dir apps/web lint` | 0 | OpenAPI/generated-contract check 与 ESLint 通过 |
| `pnpm --dir apps/web test` | 0 | 6 files / 57 tests passed |
| `pnpm --dir apps/web build` | 0 | TypeScript 与 Vite production build 通过 |
| `python scripts/verify_task011d_round2_profile.py` | 2 | 未配置 profile 时固定 `LOCAL_MVP_PROFILE_REQUIRED`；输出只含 case/status/code 和脱敏布尔值 |
| `git diff --check` | 0 | 无 whitespace error；`TASK-011B` 无 diff，`TASK-011E` 不存在 |
| 变更生产文件敏感模式扫描 | 0 | private key/cloud key/个人绝对路径/带凭据 URL 命中文件数均为 0；测试中仅保留明确 synthetic 反例 |

### Round 2 独立 Review remediation 门禁

| 命令 | 退出码 | 结果 |
|---|---:|---|
| P1-1/P1-2/P1-3 核心对抗 `pytest` | 0 | 194 passed；覆盖严格 streaming 终态/trace、冲突 exact-bind/Citation、回答偏好和 artifact |
| TASK-011D Round 2 全套定向 `pytest` | 0 | 318 passed，4 个显式 PostgreSQL profile cases skipped |
| `uv run --frozen --no-sync ruff check --no-cache .` | 0 | All checks passed |
| 7 个变更 Python/测试文件 `ruff format --check` | 0 | 7 files already formatted |
| `uv run --frozen --no-sync mypy src` | 0 | 79 source files，no issues |
| `uv run --frozen --no-sync pytest -q` | 0 | 1529 passed，105 skipped；TASK-011A/AG23 全量回归通过 |
| 三个 Python exporter + Web TypeScript contract generator | 0 | 生成物无漂移；TASK-011D 目录 15 个 JSON 全部可解析 |
| `pnpm --dir apps/web lint` | 0 | OpenAPI/generated-contract check 与 ESLint 通过 |
| `pnpm --dir apps/web test` | 0 | 6 files / 57 tests passed |
| `pnpm --dir apps/web build` | 0 | TypeScript 与 Vite production build 通过 |
| `python scripts/verify_task011d_round2_profile.py` | 2 | 无 profile 固定 `LOCAL_MVP_PROFILE_REQUIRED`，仅证明 fail closed，不计作真实联调 |
| remediation diff 敏感与范围扫描 | 0 | private/cloud/GitHub/Slack/OpenAI-style key、credential URL、static bearer、个人路径及禁止文件均 0；`TASK-011B` 无 diff，`TASK-011E` 不存在 |
| 独立只读 post-fix 对抗预审 | 0 | P1-1/P1-2/P1-3 已关闭，未发现新增代码 P0-P3；P1-4 仍作为外部验收门禁 open |

### Round 2 remediation 增量门禁

| 命令 | 退出码 | 结果 |
|---|---:|---|
| TASK-011D Round 2 全套定向 `pytest` | 0 | 330 passed，4 个显式 PostgreSQL profile cases skipped；覆盖官方 SSE alias/可选 error、20/21/50 冲突、60 Citation、持久化与篡改反例 |
| `uv run --frozen --no-sync ruff check --no-cache .` | 0 | All checks passed |
| 9 个变更 Python/测试文件 `ruff format --check` | 0 | 9 files already formatted |
| `uv run --frozen --no-sync mypy src` | 0 | 79 source files，no issues |
| `uv run --frozen --no-sync pytest -q` | 0 | 1541 passed，105 skipped；TASK-011A/AG23 全量回归通过 |
| 四个 Python/TypeScript contract generator 二次运行 | 0 | tracked diff hash 前后一致；TASK-011D 目录 15 个 JSON 全部可解析 |
| `pnpm --dir apps/web lint` | 0 | OpenAPI/generated-contract check 与 ESLint 通过 |
| `pnpm --dir apps/web test` | 0 | 6 files / 57 tests passed |
| `pnpm --dir apps/web build` | 0 | TypeScript 与 Vite production build 通过 |
| `python scripts/verify_task011d_round2_profile.py` | 2 | 显式清空 `APP_ENV` 后固定 `LOCAL_MVP_PROFILE_REQUIRED`，仅证明 fail closed，不计作真实联调 |
| 增量 diff 范围、JSON 与敏感扫描 | 0 | TASK-011B 无 diff、TASK-011E 不存在、15 个 JSON 可解析；private/cloud/vendor key、credential URL、static bearer、个人路径均 0 |
| 独立只读增量对抗复审 | 0 | P0-P3 均为 0；P1-4 真实受控联调门禁继续 open，禁止启动 Round 3 |

### Round 2 已知限制

- 本轮未获得可供该实施对话读取的显式受控真实 profile，因此没有执行真实 PostgreSQL
  `EXPLAIN`、Dataset endpoint、公网 Provider 或未发布 Chatflow API。仓库 verifier 已准备好完整
  formal lifecycle 与脱敏 artifact，但 MockTransport/离线绿灯不冒充真实集成证据。
- knowledge/public-search 是受控 provider-neutral wire contract，必须由部署侧适配已批准的
  真实 Provider；仓库未猜测任何 vendor 私有 payload。Round 2 只支持完整 top-20，更大集合
  需单独冻结可消费分页契约。
- `TASK011D_CHATFLOW_MEMORY_DISABLED`/`RETRY_DISABLED` 是受控部署 attestation；仓库能证明客户端
  不传 `conversation_id`、不 retry/不 fallback，不能仅靠本地代码证明外部未发布草稿内部节点配置。
  blocking 仍需额外 `contract-confirmed` 门禁。
- 当前 collection/turn/preparation store 是 process-local TTL/LRU，只在 PostgreSQL advisory lock 保证的单
  worker 部署中受支持。进程重启会丢失快照，读取将 fail closed；多 worker 上线必须先实现
  Redis 共享 store，不允许静默重跑 selector。
- Round 2 正式链只持久 Web projection；Round 1 已验证 Web/飞书同 snapshot 投影契约，但真实飞书
  transport/富展示/public reasoning trace 属于后续 TASK-011E，本轮未实现、未发布。
- `scoring_results` 仍无正式 expiry/supersession 语义，因此只返回当前能通过既有权威重建校验的
  全部相关批次，不推断替代关系。

## 回滚

关闭 `task011d_round2` profile，停止该单 worker（正常 shutdown 释放 advisory lock），恢复
TASK-011A 已验证 adapter/Chatflow/profile。本轮无 migration、无 Dataset/知识库/评分写入；回滚不删除
数据库、知识库、会话或已确定分数，只停用新的只读/Provider 组装路径。

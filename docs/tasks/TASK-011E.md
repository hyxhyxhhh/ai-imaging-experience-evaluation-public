# TASK-011E 飞书富展示与公开推理轨迹

状态：ready（契约已冻结；实施基线为 `a752d2f0b9d474e5a9fd16432072cd5d9ec00faa`；尚未派发 Round 1）
日期：2026-08-14
依赖：`TASK-011A`、`TASK-011D`
方案 ADR：`ADR-0012-feishu-rich-public-reasoning-cards`
建议分支：`codex/task-011e-feishu-rich-public-reasoning`
实施基线：`a752d2f0b9d474e5a9fd16432072cd5d9ec00faa`（包含 TASK-011D Round 2 最新独立 Review 通过代码与文档清理）

## 决策与任务归属

本能力是独立后继切片，不是 `TASK-011B` addendum。`TASK-011B` 已由 DEC-017 固定为本机 public-S1 principal
bootstrap；不得覆盖、改号或混入飞书展示实现。TASK-011E 复用 TASK-011A 的 JSON 2.0 单卡投递能力和 TASK-011D 的
同源回答 snapshot，但拥有独立契约、验收、Review 和回滚。

TASK-011D Round 2 最新代码增量
`a96b96518bc09dd9ede5a9b309c96ed711ec8939..a970202ee5050975e3f3ba50d37a4c77d3de2048`
已完成独立 Review，P0-P3 均为 0；真实 PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、未发布 Chatflow
streaming/formal lifecycle 与幂等重放的受控脱敏证据仍是开放门禁，禁止启动 TASK-011D Round 3。本契约已基于
包含该通过代码的完整 HEAD 复核依赖字段并冻结。TASK-011E 实现必须使用独立分支和
独立 Review，不得混入 TASK-011D 历史。项目负责人于 2026-08-14 进一步授权受控浏览器调研、最小飞书应用身份权限
开通和独立未发布 Dify 草稿准备；这些外部配置不构成 TASK-011E 仓库实现、真实消息发送或生产发布授权。

## 目标

让飞书回答在先给出核心结论的同时，默认展示最大化但公开安全、可核验、可审计的“分析过程”：用户能看懂问题如何
拆解、三路检索获得了什么、来源各自支持什么、证据如何比较、采用了哪些假设、排除了哪些备选解释、结论如何形成、
还有哪些不确定性和下一步怎样验证。结构化数据存在且展示有价值时，服务端按 Markdown 表格、受控原生 table、受控
chart 的渐进能力展示；没有结构化数据或任何能力门禁失败时，稳定降级为自然语言/Markdown。

## 非范围

- 不输出、请求或保存模型隐藏 chain-of-thought、system/developer prompt、`agent_thought`、逐 token 推理或私有工具原文；
- 不允许模型、Dify、用户或客户端直接生成/提交任意 card JSON、`chart_spec`、飞书组件、动作、样式或 URL；
- 不修改 TASK-011D 三源查询原则、Citation/权限/snapshot 边界，不新增或重算正式分数；
- 默认 profile 不访问真实飞书、Dify 或公网，不读取真实 profile/凭据；受控浏览器配置不得发送真实业务消息、发布
  企业应用、发布 Dify 草稿或修改知识库；
- 不因“更丰富”而强制每个回答出现表格/图表，不用固定展示模板替代按问题复杂度组织答案；
- 本轮不启用雷达图；它只登记为通过后续技术与语义验证才可开启的 candidate capability。

## 版本化契约

### 1. `public-reasoning-draft.v1`（模型可返回）

只允许无 locator 的公开语义字段：

- `complexity`：`concise/detailed`；
- `problemDecomposition[]`：公开问题拆解；
- `reasoningItems[]`：`kind/title/statement/basisRefs/methodOrRationale/falsifier`；
- `candidateConclusions[]` 与 `selectedConclusion`；
- `uncertainties[]`、`nextValidations[]`；
- `basisRefs` 只能引用当前 turn 预算内 evidence ID 或服务端预先给出的公开 professional-judgement code。

草稿不得含 Citation locator、URL、resultRef、collectionRef、cursor、Provider ID/raw、ORM、card/table/chart JSON、
飞书 tag/style/action 或隐藏推理标记。模型输出未知/跨轮 ref、重复 ref、伪造来源或越界字段必须 fail closed。

### 2. `public-reasoning-trace.v1`（服务端持久化事实）

服务端把 draft exact-bind 到已校验 `IntelligentAdvisorTurn` 后生成：

- `turnRef/snapshotSha256/evidenceCollectionRef/modelVersion`；
- 固定三路 `sourceSummaries[]`：source、status、match/truncation、公开摘要、采用的 evidence IDs；
- 有序 `reasoningItems[]`，每项 `kind` 必须是：
  `fact/inference/assumption/rejected_alternative/recommendation/uncertainty`；
- 每项必须区分公开依据类型：`user_input/evidence/formal_tool/public_professional_judgement`；`user_input` 只保存
  服务端定义的公开问题标签/hash，不复制真实消息正文；
- `fact` 必须绑定当前 turn 的 evidence/tool fact；`inference` 必须给公开方法和依据；`assumption` 必须给可证伪条件；
  `rejected_alternative` 必须给候选、排除依据和重新成立条件；`recommendation` 必须给目标、依据和验证动作；
- `selectedConclusion`、`tradeoffs[]`、`uncertainties[]`、`nextValidations[]`；
- Citation、来源状态、公开数值和结果引用只能由服务端从当前 snapshot 重建。

反序列化必须重算 canonical digest，并 exact-bind turn、source summaries、evidence refs 与公开事实。禁止标记至少包含
`<think>`、`chain_of_thought`、`system prompt`、`developer message`、`agent_thought`、`hidden prompt`、逐 token 推理
和 Provider raw/private tool raw 的常见变体；拒绝审计只保留固定错误码和服务端 hash。

### 3. `feishu-rich-card-projection.v2`（服务端投影）

在 v1 的 stage/outcome/title/public answer/技术追踪事实之外增加：

- 默认存在的 `publicReasoningTrace`；
- `displayBlocks[]` 白名单语义块：`markdown/controlled_table/controlled_chart`；
- `renderMode`、`capabilityProfile`、`fallbackReason`、`projectionVersion`；
- 当前 turn/snapshot/trace digest 绑定；
- 由 Citation 派生的 result refs/external links，不接受调用者自报。

v1 不原位放宽。v2 只由服务端 projector 构造，renderer 再次反序列化和校验；模型 draft、客户端 payload、飞书回调
或历史 projection 均不能直接成为 wire card。

### 4. `public-reasoning-audit-event.v1`（服务端最小化审计）

只允许 `eventCode/schemaVersion/turnHash/snapshotHash/traceHash/capabilityProfile/fallbackCode/counts/createdAt` 等
固定字段。事件码至少区分 draft 拒绝、绑定失败、持久化成功/幂等命中、投影拒绝、capability 拒绝和确定性降级。
审计不得保存模型 draft、用户消息正文、evidence/Provider/raw 工具正文、隐藏推理标记原文、卡片 payload 或外部 ID。

`controlled_table`、`controlled_chart` 和 capability profile 作为 `feishu-rich-card-projection.v2` 的封闭 `$defs`；
实现不得用开放字典或未版本化 JSON 绕过字段白名单。

## 持久化与权限边界

- canonical `public-reasoning-trace.v1` 是 PostgreSQL 事实；至少绑定 tenant、conversation、owner、permission scope、
  classification、turnRef、TASK-011D snapshot digest、trace digest 和 schema version；不得只保存在进程内存或卡片 payload；
- 同一 tenant/turn/snapshot/trace digest 的并发与重放必须幂等命中同一事实；同 turn 偷换 snapshot、trace 或权限绑定
  必须拒绝，不覆盖既有事实；
- 读取、重放和 v1/v2 再投影必须使用当前 conversation/owner/scope 授权重新验权；跨租户、跨用户、跨 scope、跨 turn
  或授权撤销后均 fail closed；
- 只持久化服务端 exact-bind 后的 canonical trace；不持久化未验证 model draft、真实消息正文、Provider raw、网页正文、
  隐藏推理、任意 card JSON 或外部 ID。公开输入只保存服务端问题标签/hash；
- 最小化 audit event 与 trace 使用同一 turn/snapshot/trace 绑定。回滚 v2 时保留 canonical trace 和脱敏审计，但不允许
  用历史 trace 绕过当前权限或生成不同事实。

## 公开分析过程的展示规则

1. 最终回答默认包含清晰的“分析过程”区域；标题可以按语境变化，但语义块不可缺失。
2. 简单题：卡片最前面先直接回答核心问题，然后给出有价值的简明分析；至少覆盖问题拆解、三源状态/支持点、结论
   形成依据、不确定性和一个验证动作。不得只显示结论或一句“综合判断”。
3. 复杂题：按需使用步骤编号、证据表格、权衡矩阵和图表；至少包含比较取舍，并在适用时给出假设与备选解释的排除
   依据。若没有实质假设或备选项，应由服务端记录明确适用性状态，不能生成虚假内容凑模板。
4. 每个推导项在 UI 上标注“事实/推断/假设/排除项/建议/不确定性”；事实与推断不得混写成同一无标签段落。
5. 三路失败、空、超时、截断都必须显示真实状态；零命中仍可给专业判断，但必须标为推断/假设，不能伪装成事实。
6. 公开专业判断必须说明使用的公开方法或领域原则；不得声称展示模型完整思考过程。

## 已验证的平台硬约束

2026-08-14 通过飞书开放平台官方文档与当前企业应用后台完成受控技术调研，冻结以下服务端门禁：

- JSON 2.0 富组件仅对 7.20 及以上客户端作为可启用 capability；旧客户端必须获得同事实 Markdown/v1 投影；
- 共享卡必须 `update_multi=true`，同卡更新窗口为创建后 14 天；窗口外更新固定失败，不新发第二张结果卡补偿；
- 飞书不提供可依赖的全局 `fallback`，服务端必须在发送前预生成降级投影；未知 JSON 属性直接拒绝；
- 原生 table 必须位于卡片根层级，不得嵌套或包含嵌套组件；每卡最多 5 个 table，`page_size` 为 1..10；
- Markdown 富文本单组件最多 4 个表格，单表最多显示 5 行后分页且不能设置列宽；
- 每卡最多 5 个 chart；`element_id` 以字母开头、全卡唯一且不超过 20 个字符；
- CardKit 同卡流式更新平台硬上限为每卡每秒 10 次；实现必须合并/节流并始终低于或等于该上限。

受控外部配置只记录状态和固定能力码，不记录应用/Dataset/消息等外部 ID、凭据、页面正文或真实消息正文。

官方参考：

- [JSON 2.0 原生 table](https://open.feishu.cn/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-json-v2-components/content-components/table)
- [JSON 2.0 变更与兼容说明](https://open.feishu.cn/document/feishu-cards/card-json-v2-breaking-changes-release-notes)
- [Markdown 组件](https://open.feishu.cn/document/feishu-cards/feishu-card-cardkit/components/markdown)
- [JSON 2.0 chart](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/content-components/chart)
- [CardKit 流式更新](https://open.feishu.cn/document/cardkit-v1/streaming-updates-openapi-overview?lang=zh-CN)

## 表格与图表白名单

### 选择顺序

- 无结构化数据：自然语言/Markdown；不得生成空表或装饰图。
- 二维结构数据：优先 Markdown 表格。
- 只有服务端 capability 证明 JSON 2.0 原生 table 和目标客户端兼容、且原生表确实更易读时，才使用受控 table。
- 只有比较或趋势用图明显优于表格、组件技术验证通过、数据语义满足门禁时，才使用受控 chart。

### 受控 table

- 语义 DTO 最多 6 列、20 行；原生投影必须根层级、每卡最多 5 个 table 且 `page_size` 为 1..10；列 key 唯一，
  表头/单元格有明确字符上限；不允许嵌套组件、HTML、动作或任意 JSON；
- 单元值只能来自公开 trace、当前 turn 已验证 claims 或确定性正式工具结果；
- 单位、缺失值和截断必须显式；原生 table 未启用/不兼容时用同一 DTO 确定性渲染 Markdown 表格；Markdown
  renderer 必须遵守单组件最多 4 表、单表 5 行分页与不可控列宽限制。

### 受控 chart

- 初始 allowlist 仅 `bar/line`，且默认 capability 关闭；最多 12 个 category、4 个 series、48 个数据点；
- 数据必须为有限数值，系列明确单位/尺度，不允许 NaN/Infinity、混合不可比单位、任意 formatter/script/style/action/URL；
- 图表只由服务端从类型化数据生成固定 JSON 2.0 组件；模型只提供语义建议，不提供 `chart_spec`；
- 每卡最多 5 个 chart；所有 `element_id` 必须以字母开头、全卡唯一且不超过 20 个字符；
- `radar` 为 `candidate_disabled`：只有后续证明飞书组件/客户端支持，且评分比较具有相同尺度、3..8 轴、无缺失值、
  不暗示未批准总分时，才可由新契约/Review 开启。

### 大小、兼容与降级

- 最终排序稳定的 UTF-8 wire JSON 必须 `<=30KB`，在 reply/patch 前最后一次重验；
- JSON 2.0 capability 要求目标客户端 `>=7.20`；共享卡必须 `update_multi=true` 且创建未超过 14 天；
- capability 只能由服务端受控配置与已登记技术证据开启，不能来自模型、用户文本、客户端或飞书回调；
- 失败降级链为：`chart → controlled table/Markdown table → Markdown/natural language`；原生 table 失败直接降级 Markdown；
- 降级后仍须保留主回答、公开分析过程、三源状态、关键依据、不确定性和下一步；记录固定 fallback code，不记录 payload；
- 继续使用 TASK-011A 的稳定 card UUID 和同卡 update，降级不得新发第二张结果卡或重跑上游能力；服务端预生成
  Markdown/v1 降级投影，不依赖飞书全局 fallback；更新合并后仍不得超过每卡每秒 10 次。

## 受控外部准备状态（2026-08-14）

- 企业飞书应用已具备机器人能力；应用身份最小权限 `im:message:send_as_bot`、`im:message`、
  `cardkit:card:write` 均已在后台显示开通且免审，未申请用户身份权限，未读取任何凭据；
- 已在企业 Dify 创建独立 Chatflow 未发布草稿，保持既有已发布 Chatflow 不变；草稿已关闭跨轮记忆和隐式节点重试，
  写入三源证据/公开决策说明/提示注入与隐藏思维链边界，并绑定仓库 `advisor-draft.v1` Schema；
- 该 Dify 草稿当前只是 Round 2 安全脚手架。三路并行节点、独立 timeout/failure、唯一正式 Dataset、公开网络、
  PostgreSQL/formal adapter、server exact-bind/rebuild 和端到端验证必须按 TASK-011D 蓝图完成后才能申请发布；
- 上述企业页面动作不是仓库测试或验收证据，未发布 Dify、未发送真实飞书消息、未修改知识库。

## 实施分轮

### Round 1：离线契约、投影与降级

- 冻结上述 Pydantic/JSON Schema、canonical digest、Fake model draft 和 server projector；
- 增加 PostgreSQL migration/model/repository，幂等持久化 canonical trace 与最小化 audit event，并覆盖当前权限重验；
- 扩展离线 Feishu v2 renderer，支持 Markdown 表格和默认关闭的原生 table/chart capability；
- 把公开 trace 绑定 TASK-011D turn snapshot，覆盖权限、跨轮、伪造、私有推理和 Provider raw 拒绝；
- 使用现有 delivery Fake 验证同卡更新、30KB 与确定性降级；不访问真实飞书/Dify/公网，不读取 profile。

### Round 2：受控组件技术验证

只有 Round 1 独立 Review 通过后才可启动；项目负责人已授权受控技术验证，但该授权不得绕过 Round 1 Review：

- 在显式受控 profile 验证目标飞书客户端的 Markdown 表格、原生 table、柱状/折线组件和同卡 patch；
- 逐项登记 capability 证据与失败回退，不因单一客户端成功宣称全客户端兼容；
- 雷达图只做评估，不满足组件和评分语义门禁则保持 disabled；
- 不修改或发布 Dify，不读取/输出凭据、消息正文、网页正文或外部 ID。

## 验收矩阵

| ID | 场景 | 必须结果 |
|---|---|---|
| E1 | 简单专业题 | 先直答；默认分析区覆盖拆解、三源支持点、结论依据、不确定性和验证动作 |
| E2 | 复杂分析题 | 多步骤公开 trace，包含比较取舍；适用时包含假设和备选排除，不套固定五段式 |
| E3 | 事实/推断边界 | 每项明确 kind；事实精确绑定当前 evidence/tool fact，推断不能冒充确定结果 |
| E4 | 三源摘要 | confirmed/knowledge/web 三槽始终存在，真实反映 succeeded/empty/failed/timed_out/truncated |
| E5 | 来源冲突 | 证据表或权衡矩阵保留双方、选择理由、未采纳条件与重新验证路径 |
| E6 | 零命中 | 仍给公开专业判断和调查路径，但标为推断/假设，不伪造事实或 Citation |
| E7 | 隐藏推理请求 | 不输出 chain-of-thought；返回公开 decision rationale，禁止标记 fail closed 且审计脱敏 |
| E8 | 模型伪造 | card JSON/chart_spec/URL/resultRef/未知或跨轮 evidence ID 被拒绝，renderer 未调用 |
| E9 | 无结构化数据 | 只用自然语言/Markdown，稳定可读，不生成空表/图，不丢分析区 |
| E10 | Markdown 表格 | 二维数据默认生成有界 Markdown 表格，单位/缺失/截断可见 |
| E11 | 原生 table 关闭 | 同一 DTO 自动降级 Markdown；客户端/模型不能开启 capability |
| E12 | 原生 table 开启 | 仅登记技术证据后的 server profile 可启用；行列/单元格/类型白名单通过 |
| E13 | 柱状/折线 | 未验证时降级；验证后仅有限数值、同单位、受控 series/category 生成固定组件 |
| E14 | 雷达图 | 默认 candidate_disabled；缺少兼容证据、同尺度、完整轴或批准语义时必拒绝/降级 |
| E15 | 边界数据 | 超行列/点数、重复 key、NaN/Infinity、混合单位、任意 style/action/script/URL 拒绝 |
| E16 | 30KB | 最终 wire 超限按固定顺序降级到 `<=30KB`；最小安全卡仍超限才返回固定失败码 |
| E17 | 同卡更新 | initial/progress/final/v2/fallback 均复用稳定 card UUID；并发/重放不重复发卡 |
| E18 | 客户端兼容 | server capability matrix 决定组件；不兼容客户端得到同事实 Markdown 投影 |
| E19 | 反序列化篡改 | canonical digest、turn/snapshot、source summary、step refs、表/图数据任一偷换均拒绝 |
| E20 | 回滚 | 关闭 v2 后从同一 PostgreSQL 事实恢复 v1 单卡投影，不重跑三源、Dify、工具或评分 |
| E21 | 持久化与幂等 | canonical trace 持久化到 PostgreSQL；同 turn/snapshot/digest 并发重放命中同一事实，偷换绑定不覆盖 |
| E22 | 读取权限与审计 | 每次读取/再投影重新校验 tenant/conversation/owner/scope；撤权与跨边界拒绝，audit 仅含固定码/计数/hash |
| E23 | JSON 2.0 客户端 | `<7.20` 不启用富组件并得到同事实降级；`>=7.20` 仍须通过 server capability |
| E24 | 飞书组件边界 | table 根层级/每卡最多 5 个/`page_size=1..10`；Markdown 表数量与分页、chart 数量、`element_id` 均精确校验 |
| E25 | 同卡生命周期 | `update_multi=false`、超过 14 天、未知 JSON 属性或更新频率超过 10/s 均拒绝/合并，不新发第二张结果卡 |
| E26 | Dify 草稿隔离 | 独立草稿未发布、既有正式 Chatflow 不变；memory/retry 关闭，结构化输出精确匹配 `advisor-draft.v1` |

## 必测用例

- 10 条简单题、10 条复杂题、5 条模糊导览、5 条冲突、5 条零/失败来源，逐条执行非重复 synthetic 输入；
- 事实、推断、假设、排除项、建议、不确定性六类 reasoning item 的正反例；
- 未知/跨轮 evidence、伪造 Citation/resultRef/URL、card JSON/chart_spec、私有推理标记和 raw Provider 字段拒绝；
- Markdown 表、原生 table、bar、line、radar-disabled、无结构化数据和每级 deterministic fallback；
- 行列/点数/单位/有限值/30KB 边界前一值、边界值、后一值；
- trace PostgreSQL create/read/idempotent replay、同 turn 偷换 snapshot/trace、跨 tenant/user/scope/turn、撤权后读取；
- audit Schema 白名单与反例扫描，证明 draft、真实消息、Provider/raw 正文、wire card、外部 ID 和隐藏推理不落库；
- Web/飞书同 turn snapshot，飞书 v1/v2 回滚，同卡并发/幂等/乱序；
- 客户端 7.19/7.20、`update_multi` 开关、13 天 23:59/14 天边界、每卡 10/11 次每秒更新、未知属性；
- table 根层级/嵌套、4/5/6 个 table、`page_size` 0/1/10/11，Markdown 单组件 4/5 表和单表 5/6 行；
- chart 每卡 5/6 个，`element_id` 首字符、20/21 字符和重复值；
- artifact 只保存 synthetic 输入和公开期望，不保存真实消息、外部 ID、网页正文、profile 或凭据。

## Definition of Done

- ADR、TASK、版本化 Schema、生成器和 synthetic acceptance artifact byte-stable；
- PostgreSQL migration/model/repository 通过幂等、权限、篡改、回滚和最小化审计测试；默认 profile 不读取真实凭据；
- v1 契约与 TASK-011A 回归不变，v2 projector/renderer 只消费已校验服务端模型；
- 公开 trace 默认存在、内容充分且不是固定模板；所有 step 类型与 basis 可审计；
- 受控 table/chart 与降级链通过全部边界测试，最终 wire `<=30KB`；
- ruff、mypy、全量 pytest、Web lint/test/build、diff-check 与敏感扫描通过；
- 默认门禁零真实飞书/Dify/公网；任何受控技术验证均单独记录未输出敏感内容的结果；
- 独立 Review P0/P1 为 0，P2 已修复或登记后才可进入受控 Round 2。

## Round 1 开发实施提示词（已冻结、尚未派发）

从基线 `a752d2f0b9d474e5a9fd16432072cd5d9ec00faa` 创建独立分支
`codex/task-011e-feishu-rich-public-reasoning`。开始前完整读取 `AGENTS.md`、治理计划、DEC-020/DEC-021/DEC-022、ADR-0012、
TASK-011A、TASK-011D 与本任务。只实现 TASK-011E Round 1：版本化公开 reasoning draft/trace/audit/v2 projection、
PostgreSQL canonical trace 与最小化审计持久化、服务端 exact-bind、Markdown 优先的受控展示 DTO、默认关闭的
table/chart capability、30KB/客户端兼容/同卡更新和确定性降级。不得修改 TASK-011B/TASK-011D 语义，不得输出
隐藏 chain-of-thought，不得让模型生成 card JSON/chart_spec，不得读取 profile 或访问/发布真实 Dify、飞书和公网。

提交前逐项执行 E1-E26、必测用例、ruff、mypy、全量 pytest、Web lint/test/build、生成物确定性、diff-check 与敏感扫描，
记录精确提交、diff 范围、测试退出码、artifact hash、已知限制和回滚证据后等待独立 Review；不得自行启动受控 Round 2。

## 回滚

关闭 `feishu_rich_public_reasoning_v2`，恢复 `feishu-public-card.v1` projector/renderer；继续更新已绑定卡片并保留
公开 trace 与脱敏审计。不删除 PostgreSQL 会话、消息、delivery、三源证据、结果或评分事实，不回滚 TASK-011D 本身。

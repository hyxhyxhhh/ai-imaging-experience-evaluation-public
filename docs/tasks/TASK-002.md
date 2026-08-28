# TASK-002 正式 contracts v1 与状态机基线

状态：done
实施者：Codex
审查：独立 Codex review 任务或新对话
关联里程碑：M0

## 背景和目标

TASK-001 已在 `f151e02` 完成 Python/FastAPI 根工程和 `knowledge_research` clean-HEAD 行为冻结。本任务在不引入数据库、计算器或新业务 API 的前提下，建立后续 TASK-003、确定性评分、Dify 编排和正式 API 共用的 Pydantic contracts v1 与纯状态机基线。

现有 TASK-DEMO 契约承载可运行的 Fake/Dify 对话链路，必须保持兼容。正式契约使用独立的 `contracts.domain_v1` 命名空间、`V1` 类名和显式导出，避免与 Demo `Conversation/Message`、Dify `Citation`、Business `EvidenceRef`、`BusinessResultSnapshot` 混用。

## 范围

- 单点定义正式核心枚举和八类状态机的合法迁移矩阵、终态判断及纯函数校验。
- 建立正式 Conversation/Message、ParsedQuery/AgentRoute、Dify request/answer/provenance、Evidence、FormulaDefinition、ScoreResult/ScoreItem、AgentOutput、DomainEvent、KnowledgeExportManifest v1 契约。
- 扩展共享 `AgentKey` 为 `basic_qa`、`kei_explain`、`comparison_insight`、`jira_analysis`、`report_draft`，保留现有运行时显式路由边界。
- 为正式模型建立 camelCase、`extra=forbid`、带时区时间、字符串/集合/正文/引用数量、哈希和总 JSON 字节上限。
- 建立固定、脱敏、明确 synthetic 的 valid/invalid fixture、JSON Schema 快照和确定性生成器。
- 同步因共享 `AgentKey` 和字段限长产生的 OpenAPI/前端生成类型变化。

## 非范围

- 不引入 SQLAlchemy、Alembic、PostgreSQL、Redis、migration 或 repository。
- 不新增 FastAPI 业务端点，不修改 Web 交互或视觉，不启动 TASK-003。
- 不访问或修改 Dify/TranAI，不读取 `.env`，不执行真实网络请求。
- 不解析真实工作簿，不实现公式解析/执行、单位换算、评分计算或正式审批。
- 不填写真实项目阈值、权重、公式、分数或业务结论。
- 不修改、清理、提交或依赖只读 `knowledge_research/` 工作树。

## 输入和依赖

- 已验收起点：`f151e02 docs: close TASK-001 after review`。
- 分支：`codex/task-002`，从 `f151e02` 创建。
- Python/Pydantic 事实源：`src/contracts/`；现有 Demo API/OpenAPI 兼容层必须保持回归。
- 上位设计：概要设计 v1.7、详细设计正式稿 v1.5（文件名 v1.4）、知识底座资料清单、AGENTS/Codex 附录/MASTER PLAN/DECISION LOG。
- `knowledge_research` clean HEAD：`59b8b513bb40909e214b2f47758d99336dcaca7b`；两处用户既有修改只核验状态和文件指纹，不读取为输入、不触碰。

## 修改模块

- `src/contracts/models.py`：共享 `AgentKey` 扩展及现有 Provider 字段限长。
- `src/contracts/domain_v1/`：正式 v1 枚举、状态机和领域契约。
- `scripts/generate_contract_v1_artifacts.py`：确定性 fixture/Schema 生成。
- `tests/contracts/`、`tests/fixtures/contracts/v1/`：契约、状态机、fixture、Schema 和兼容回归。
- `apps/web/openapi.json`：共享 OpenAPI 变化；生成 TypeScript 经漂移门禁验证，无手工 DTO 修改。
- `.gitattributes`：受控 JSON/JSONL/Schema fixture 固定 LF。
- 本任务文件和 `MASTER_PLAN.md`：范围、证据和状态。

## 契约、数据和状态影响

- Pydantic v2 是正式 v1 契约、JSON Schema 和枚举的事实源；外部 JSON 使用 camelCase。
- 正式 `EvidenceV1`、Dify `Citation`、Demo `business.EvidenceRef` 三层隔离，无自动升级或转换函数。
- 正式 `ScoreResultV1` 与 synthetic `BusinessResultSnapshot` 隔离；本任务描述结构，不产生结果。
- `models.Intent` 是第一周 Demo 意图，`orchestration.QueryIntent` 是受控编排计划意图；正式 `ParsedQueryV1` 使用后者并提供显式 Demo 映射。
- 正式 Conversation/Message 只在 `contracts.domain_v1` 中提供，不替换当前 InMemory Demo DTO。
- 八类状态只按受控映射迁移；本任务不实现命令、持久化、行锁、幂等或副作用。
- `Officiality.formal` 仅为未来兼容保留枚举值；在没有批准门禁契约前，v1 校验器拒绝构造正式评分结果。
- Dify chat 请求的版本由 `DIFY_CHAT_REQUEST_SCHEMA_VERSION` 常量冻结；实际 Provider payload 只包含官方字段并剔除内部版本和空值。

## 验收条件

- [x] 核心枚举由 Python 单点定义，值与正式设计一致，公开导出明确。
- [x] KnowledgePublication、TestRun、WorkflowRun、WorkflowNode、ComparisonRun、Finding、Report、Channel 八类状态机具备完整映射、`allowed_transitions`、`can_transition`、`validate_transition` 和终态判断。
- [x] 正式 Conversation/Message、ParsedQuery/AgentRoute、Dify、Evidence、Formula/Score、AgentOutput、DomainEvent、KnowledgeExportManifest v1 均为 extra-forbid、camelCase、版本化或显式版本常量、限长模型。
- [x] Conversation 归档、Message role/type、Evidence source/locator、ScoreResult 状态/数值、AgentOutput 引用、Manifest 完整性等非法组合被拒绝。
- [x] `formal` 不能仅靠字段赋值获得；fixture 仅含明确 synthetic 的 development/reviewed candidate。
- [x] 所有合法 fixture 可解析，非法 fixture 被相应模型或上下文引用校验拒绝。
- [x] fixture 使用固定 ID/时间、LF、无随机值、无个人路径、无真实规则/公式/权重/分数或受限正文。
- [x] 相同输入连续生成 36 个 fixture/JSON Schema 两次逐字节一致，并与受版本控制产物一致。
- [x] 旧 `basic_qa`、Fake/Dify/Demo API 回归未破坏；未知 AgentKey 继续拒绝。
- [x] OpenAPI 和前端生成类型同步，前端 contracts/lint/test/build 通过。
- [x] 默认验证零外部网络；`.env` 未读取；`knowledge_research` 状态与两处用户修改指纹前后完全一致。
- [x] 任务先推进到 `review`，独立复审无新增 P0-P3 后再更新为 `done`。

## 必测用例

- 每类状态机的全部合法迁移、代表性非法跳转、终态退出和未知状态；覆盖 failed/retrying、cancelling/cancelled、waiting_human/awaiting_review。
- Conversation active/archived 与 archivedAt、非负 rowVersion、所有时间带时区。
- Message 三种 role 与判别 content 匹配；拒绝 prompt/thought/provider raw 类型和额外字段。
- 五个 AgentKey、旧 Demo Intent 到 QueryIntent 显式映射、路由能力匹配、未知 key/intent/能力拒绝。
- Dify inputs 白名单、streaming、精确传输 payload、Provider ID/引用限长、Citation 唯一性/冲突数/Dataset provenance；Dify Citation 不可解析为 EvidenceV1。
- Evidence 六类 sourceKind 与 locator 判别联合正反例、SHA-256、confidence、excerpt、scope。
- FormulaDefinition synthetic 正常/冲突；ScoreResult calculated/unavailable/formal/缺 provenance/数值组合；ScoreItem 状态组合。
- AgentOutput 本地引用集合存在性、分数结论只能引用 ScoreResult；缺失 evidence/rule/formula/score 引用拒绝。
- DomainEvent JSONL 顺序、schemaVersion、correlationId 和 causation 链；未知事件字段拒绝。
- KnowledgeExportManifest valid、hash 错误、classification/permission 错误、路径逃逸、计数/字节不一致。
- JSON Schema 两次生成逐字节一致；OpenAPI snapshot 与现有 API 同步。

## 风险和回滚

- 正式模型与 Demo 同名可能造成误导：使用独立 `domain_v1` 命名空间、V1 类名，不在根包重导出同名正式模型。
- 契约完整性可能提前固化未批准业务规则：只固化结构、枚举和 synthetic 数据；真实公式、权重、阈值继续门禁。
- 共享 AgentKey 扩展可能使 router 接受未配置目标：Pydantic 只识别 key，实际 AgentRouter 仍由显式注册表拒绝未配置路由，并有回归测试。
- KnowledgePublication 的 `retrying` 允许回到 fetching/parsing/building；未来命令层必须携带并校验原失败阶段，本任务不伪造持久化上下文。
- 回滚：按逻辑提交逆序撤销正式 contracts、fixture/tests 和文档证据；不涉及数据库、外部配置或不可逆数据迁移。

## 实施记录

- 2026-08-06：确认根工作树以 `f151e02` 为干净起点，创建 `codex/task-002`；完整读取治理、正式设计、知识底座资料、现有 contracts 和依赖测试。
- 2026-08-06：冻结兼容分层；正式模型进入 `contracts.domain_v1`，根 `contracts` 保留 Demo 导出，共享 `AgentKey` 是唯一预期直接影响现有 OpenAPI 的枚举。
- 2026-08-06：提交 `ce61f00 feat: add contracts v1 and state machines`，建立核心模型、八类状态机、限长和交叉字段门禁。
- 2026-08-06：提交 `ba25fd5 test: add contracts v1 fixtures and schema regression`，建立 34 个 synthetic fixture/Schema 产物及合法、非法、引用解析和确定性回归。
- 2026-08-06：提交 `2bd5a18 chore: pin contracts v1 fixture line endings`，固定受控产物为 LF。
- 2026-08-06：提交 `c7edf2e fix: align Dify request transport contract`；内部请求版本常量不进入 Provider body，空字段不发送，并加入精确传输体测试。
- 2026-08-06：提交 `fdbf4f9 fix: enforce Dify public response boundary`；公开导出请求版本常量，并在正式回答契约中拒绝 `<think>` 私有推理标记、未列入白名单的 inputs 和 Provider 原始字段。
- 2026-08-06：独立 Review `f151e02..3110683` 未通过，发现 6 个 P1、4 个 P2；任务保持 `review`，未启动 TASK-003。findings 为 Dify 引用状态升级、意图与路由能力脱节、Agent 状态/结论矛盾、引用目录缺少版本/哈希/权限、Manifest 来源链和规范路径不完整、returned 报告被重开，以及事件 actor 形状、表达式哈希、自替代、UTC、思维过程存储边界问题。
- 2026-08-06：提交 `2a91f52 fix: harden contracts v1 review boundaries`，逐项关闭上述 findings：建立回答状态—Citation 状态—Dataset 矩阵和意图必需能力；恢复受限候选结论并建立 Agent 状态矩阵；用服务端权威记录校验 Evidence、Rule 版本、Formula 哈希/来源/适用范围/权限和 ScoreResult 哈希有效标记；补齐正式 Manifest 来源字段与规范路径；returned 报告版本改为终态；事件改为嵌套 actor；表达式哈希、自替代、UTC 规范化和公开文本推理标记均加入硬门禁与对抗测试。
- 2026-08-06：提交 `6dd6c1d test: freeze authoritative Agent reference catalog`，将服务端权威引用目录纳入独立 `agent-reference-catalog.v1` Schema 和 synthetic fixture，避免关键版本/哈希/权限/适用范围校验只有代码而没有受控契约快照。
- 2026-08-06：第二轮独立复审确认上一轮大部分问题已关闭，但仍发现 1 个 P1、3 个 P2；任务继续保持 `review`。findings 为 AgentOutput 缺少正向引用完整性/强制人工复核矩阵、`pageContextJson` 可绕过页面上下文白名单、BusinessEvent 摘要可保存私有推理标记，以及 Manifest `sourceUri` 可接受本机绝对路径。
- 2026-08-06：提交 `cfe681f fix: close TASK-002 review completeness gaps`：`analysis_completed`/`conflict` 必须包含有引用 Finding，ScoreResult 结论必须包含 Formula 引用；低置信度、高风险或规则引用为空的 Finding 强制人工复核；Dify 嵌入页面上下文先解析为 `ControlledPageContext` 再规范化序列化；BusinessEvent 摘要复用公开文本门禁；Manifest 只接受 HTTPS/`storage://` 且拒绝凭据和 OS 本地绝对路径。新增覆盖全部攻击输入的对抗测试，并把规范化页面上下文冻结进 synthetic Dify request fixture。
- 2026-08-06：第三轮独立复审以 `c89d6f4` 为被审 HEAD，仍发现 1 个 P1、1 个 P2：Finding 只要求 Evidence/Rule 至少一类而没有落实双引用完整性；`sourceUri` 仍允许 query/fragment 携带凭据。任务继续保持 `review`，TASK-003 未启动。
- 2026-08-06：提交 `6918088 fix: require complete Finding provenance`：每个 Finding 分别要求至少一条 Evidence 和一条 Rule Reference，并在 AgentOutput 层重复执行双引用完整性校验；缺 Evidence 且关闭复核、缺 Rule 且开启复核两个攻击用例均被独立拒绝。Manifest 来源 URI 在 scheme、userinfo 和本地路径门禁之外，无条件拒绝 query 与 fragment，覆盖 `access_token` 和 fragment token 攻击。
- 2026-08-06：第四轮独立复审以 `672f796` 为被审 HEAD；确认第三轮 Python 运行时问题关闭，但发现 1 个新 P2：生成的正式 JSON Schema 未把 `evidenceRefs`/`ruleRefs` 声明为必填且非空。任务继续保持 `review`，TASK-003 未启动。
- 2026-08-06：提交 `3bdf247 fix: encode Finding provenance in JSON Schema`：两个 Finding 引用字段改为无默认值且 `min_length=1`；重新生成受控 AgentOutput Schema，明确写入 required 与 `minItems: 1`。新增回归同时比较 Pydantic 运行时 Schema 与受版本控制 Schema，并逐字段断言 required、minItems 和无 default，使外部 Schema 消费方与 Python 运行时执行相同双引用门禁。
- 2026-08-06：独立复审 `672f796..602ae6e` 通过，无新增 P0-P3 finding。复审确认双引用字段在 Pydantic 与受控 JSON Schema 中均为必填且非空，缺字段/空数组拒绝、合法双引用通过；复跑后端 324/324、contracts 196/196、API 117/117、Ruff、mypy、前端 contracts/lint、Vitest 19/19、build 和 36 个确定性产物均通过，敏感扫描为 0，TASK-003/`knowledge_research` 无变化。
- 2026-08-06：未运行 Playwright；本任务未改变任何运行时 API 行为或 Web UI，前端以 OpenAPI 漂移、类型、Vitest 和生产构建回归验证。

## Fixture 与 Schema 清单

- Conversation/Message：`conversation.valid.json`、`conversation.invalid.json`、`message.valid.json`。
- 查询与 Dify：`parsed-query.valid.json`、`parsed-query.invalid.json`、`dify-chat-request.valid.json`、`dify-answer.success.json`、`dify-answer.insufficient.json`、`dify-answer.invalid-provenance.json`。
- Evidence/Formula/Score：`evidence.valid.json`、`evidence.invalid-locator.json`、`formula-definition.synthetic.valid.json`、`formula-definition.synthetic.conflict.json`、`score-result.calculated-candidate.valid.json`、`score-result.unavailable.valid.json`、`score-result.invalid-missing-provenance.json`。
- Agent/Knowledge/Event：`agent-output.valid.json`、`agent-output.invalid-reference.json`、`agent-reference-catalog.valid.json`、`knowledge-export-manifest.valid.json`、`knowledge-export-manifest.invalid-hash.json`、`knowledge-export-manifest.invalid-classification-permission.json`、`workflow-events.jsonl`。
- JSON Schema：`schema/` 下的 agent-output、agent-reference-catalog、agent-route、conversation、dify-answer、dify-chat-request、domain-event、evidence、formula-definition、knowledge-export-manifest、message、parsed-query、score-result，共 13 个受控 Schema。
- 总计 36 个受版本控制产物；全部由同一生成器产生并与两次独立输出逐字节比较。

## 完整验证命令与结果

| 命令 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 冻结依赖检查 34 个包 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | 324/324 通过 |
| `uv run mypy apps src tests scripts` | 0 | 57 个源文件无问题 |
| `uv run pytest tests/contracts -q` | 0 | 196/196；正式契约、状态、artifact、运行时/JSON Schema 双引用一致性和 OpenAPI 回归通过 |
| `uv run pytest tests/api -q` | 0 | 117/117；现有 Demo/Fake/Dify API 回归通过 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | lockfile 已同步；pnpm 11.16.0 |
| `pnpm --dir apps/web contracts:generate` | 0 | OpenAPI 生成 TypeScript 成功，生成后无未提交漂移 |
| `pnpm --dir apps/web contracts:check` | 0 | 通过 |
| `pnpm --dir apps/web lint` | 0 | contracts check + ESLint 通过，0 warning |
| `pnpm --dir apps/web test` | 0 | 2 files，19/19 通过 |
| `pnpm --dir apps/web build` | 0 | 构建通过；主 JS 653.76 kB，仅既有超过 500 kB 警告 |
| artifact 生成两次并与受控目录比较 SHA-256 | 0 | 36 个文件：first = second = tracked，逐字节一致 |
| Markdown 围栏与治理引用检查 | 0 | 44 个 Markdown 未闭合围栏 0；治理/设计引用 9/9 存在 |
| 跟踪文件、fixture、`.env` 与只读参考边界扫描 | 0 | 真实 Key、私钥材料、个人绝对路径、Provider 原始字段/推理标记/工作簿正文命中 0；`.env` 忽略且未跟踪，`.env.example` 已跟踪 |
| `git diff --check` | 0 | 通过 |

## 安全与只读边界证据

- `.env` 继续被 `.gitignore` 排除且未被跟踪；任务期间未读取其内容。
- 默认测试未启用真实 Provider profile，未访问 Dify/TranAI 或其他外部服务。
- 新 fixture/Schema 的高风险 Key、私钥、个人绝对路径、真实 Dataset/App ID、真实产品名、受限正文扫描为 0；生成器测试同时执行相同门禁。
- Python 生产代码未 import `knowledge_research`；正式 fixture 不包含嵌套仓库路径或工作树内容。
- `knowledge_research` 前后 HEAD 均为 `59b8b513bb40909e214b2f47758d99336dcaca7b`，porcelain v2 均且仅有相同两条用户 `.M`。
- `docs/CLI命令说明.md` 前后长度 `11929`、SHA-256 `AD99352945A4B2D88EC2DCFB51D977AEA023D9E1024EC9CF8064CA527048192F`。
- `docs/feishu-wiki-数据构建检索测试报告.md` 前后长度 `25235`、SHA-256 `13C4E4476D9929513D7F9EB27269B8492F448BD19B6AC7E278282DDAEC113B27`。

## 已知限制

- 本任务只有契约和纯状态机，没有持久化、事务、行版本命令处理或数据库约束；这些属于 TASK-003 及后续任务。
- FormulaDefinition/ScoreResult 描述输入、来源和快照，不解析或执行公式，也不证明模型选择了正确规则。
- Agent 权威引用目录目前只有契约与纯校验器；后续 repository 必须从业务事实库构造目录，不能接受 Agent 或浏览器提供目录内容。
- `Officiality.formal` 在本版本中被硬拒绝；正式批准授权契约尚未设计。
- `retrying` 回到原处理阶段需要未来命令上下文继续收紧，纯状态枚举无法单独证明原失败阶段。
- Web 生产包仍有 653.76 kB chunk 警告，本任务未做视觉或代码拆分重构。

## 实现自查

- 完整 diff 仅涉及 contracts v1、状态机、合成 fixture/Schema、契约测试、OpenAPI 同步和任务治理文件。
- 未新增运行时端点、数据库依赖、migration、真实业务数据或网络调用。
- Provider Citation、Demo EvidenceRef、正式 EvidenceV1 的类型和信任边界保持分离。
- Dify Provider payload 经过专用方法序列化，不会携带内部 schemaVersion 或空白名单字段。
- Dify `pageContextJson` 不再作为不透明字符串信任；只接受 `ControlledPageContext` 白名单字段并输出确定性 canonical JSON。
- AgentOutput 的引用完整性与强制人工复核条件在模型构造阶段执行；每个正式 Finding 同时要求非空 Evidence 和 Rule Reference，权威目录继续在独立的服务端引用解析阶段校验存在性、版本、权限和适用范围。
- AgentFinding 的 Pydantic 字段和正式 JSON Schema 使用同一必填/非空定义；受控 Schema 明确包含 required `evidenceRefs`/`ruleRefs` 及各自 `minItems: 1`，不依赖仅 Python 可见的 model validator。
- Knowledge Manifest `sourceUri` 只接受无 userinfo、query、fragment 的 HTTPS 和 `storage://` 逻辑 URI；本机文件 scheme、URI 凭据和内嵌 OS 绝对路径均被拒绝。
- 全量后端和前端回归通过；构建警告、未运行 Playwright及后续状态上下文限制均如实记录。

## 独立 Review 结论

- 最终独立复审范围：`672f796..602ae6e`。
- 结论：通过，无新增 P0-P3 finding。
- 历次 findings 已全部关闭；Pydantic/JSON Schema、状态机、Agent/Dify/Evidence/Formula/ScoreResult、fixture 确定性、OpenAPI 兼容和安全边界均满足 TASK-002 门禁。
- TASK-002 更新为 `done`；本关闭提交不启动或实施 TASK-003。

## 复验结果

独立复审 `672f796..602ae6e` 通过，无新增 P0-P3 finding。TASK-002 已完成，可在独立任务和分支中启动 TASK-003。

# TASK-011A 企业飞书 MVP 纵向闭环

状态：done（A1-A14 已满足；Round 8K 最终独立 Review 范围 `ea1b7b9..f6fc236` 无 P0-P3 finding）
日期：2026-08-11
实施分支：`codex/task-011a-feishu-mvp`
前置任务：`TASK-COLLAB-001`（已合并至 `main` `60e1e7b`）
历史治理前置：`TASK-011B`（下游受控运行已证明唯一 active public-S1 映射可用，不再阻塞本任务；不得据此扩大到 S2 或生产目录同步）
方案 ADR：`ADR-0010-feishu-mvp-channel-boundary`

## 目标

让领导及同租户员工在企业飞书单聊或内部群聊 `@机器人` 完成自然语言提问，看到可信处理中进度，获得知识问答和已批准的 AG23 基础档位结果、受控来源/边界说明和可追踪 ID；Web 与飞书复用同一 PostgreSQL 事实。

## 范围

- 企业自建应用长连接事件接收适配器。
- 飞书官方 SDK 长连接鉴权/加密边界、事件版本校验和安全拒绝路径；不复制 webhook 验签解密。
- 飞书用户到项目 `tenant/user/scope/classification` 的服务端映射。
- 同租户单聊与内部群聊 `@机器人`；外部群、跨租户、机器人消息和未 @ 群消息拒绝或忽略。
- 用户已批准：公开知识回答和 AG23 基础档位在同一企业租户内全员可见；受限原文、密钥、Prompt、Provider 原始响应和未批准评分仍禁止展示。
- `message_id` 幂等、Command 投递、重复/乱序/超时/失败语义。
- 复用 formal Conversation/Command、现有 Dify Gateway 和 PostgreSQL 公开事件。
- 处理中消息/卡片阶段更新、最终结果卡片、受控引用和 trace/request ID。
- AG23 运行对象的服务端确定性解析：唯一候选才绑定 `activeRunRef`，零个或多个候选进入澄清。
- 审计事件、最小权限、默认 Fake/离线测试、显式真实 smoke profile。
- 停用/回滚开关、失败补偿和领导演示 runbook。

## 非范围

不实现普通 webhook 主链、群聊全部消息监听、真实密钥入库、生产公网暴露、独立业务数据库、独立评分逻辑、未批准公式、完整 KEI/KEP/总分、自动报告发布、模型思维链/Prompt/原始 Provider 响应展示。运行时代码和离线门禁完成前不访问飞书管理页；真实配置与发布另行受控执行。

## 验收矩阵

| ID | 验收项 | 必须证据 |
|---|---|---|
| A1 | 长连接与安全边界 | Fake SDK 合法/非法事件 fixture；3 秒回调预算、版本错误、SDK 异常和拒绝测试；不实现 webhook 验签解密 |
| A2 | 租户与身份映射 | `tenant_key/app_id/open_id` 服务端映射；跨租户、外部群和伪造字段被拒；同租户公开输出可见 |
| A3 | Formal API 复用 | 创建既有 Conversation/Command；无第二套评分/会话事实 |
| A4 | 幂等 | 同一 `message_id` 重放只产生一个 Command、结果和可证明的补发行为 |
| A5 | 可靠性 | 重连、重复、乱序、超时、发送失败和有限重试测试；状态不回退 |
| A6 | 公开进度 | 卡片只来自 PostgreSQL 已持久化公开事件；不展示模型思维过程 |
| A7 | 最终结果 | 从授权 PostgreSQL snapshot 重建；引用受控；AG23 明示边界 |
| A8 | 审计 | 接收、拒绝、映射、命令、投影、失败和回滚均有脱敏 trace/request 记录 |
| A9 | 权限/凭据 | 最小权限清单；凭据只在服务端 profile；默认测试无飞书网络 |
| A10 | 回滚 | 停用入口后 Web/formal API 仍可用；事实不丢失；步骤可执行 |
| A11 | 质量门禁 | uv、Ruff、pytest、真实 PostgreSQL、mypy；前端 contracts/lint/test/build |
| A12 | 领导演示 | 提问→处理中→结果→引用/边界→trace；失败路径可解释且不泄密 |
| A13 | 单聊与内部群聊 | 单聊和群内 @ 均通过；未 @、bot 消息、外部群和跨租户不执行命令 |
| A14 | AG23 运行绑定 | 唯一授权候选成功；零/多候选澄清；用户或模型伪造 UUID 不驱动评分 |

## 必测场景

1. 知识问答成功、无命中、引用不足和服务失败。
2. AG23 基础档位唯一运行匹配成功，并显示“不含未具备变量的扣分项”；零/多候选进入澄清。
3. 同一 `message_id` 连续、并发、重连后重放。
4. SDK 事件异常、未知用户、跨租户、外部群、机器人消息、未 @ 群消息和伪造权限字段。
5. 事件乱序、卡片超时、发送失败、重试上限和人工回放。
6. 停用 profile 后 Web/formal API 正常，恢复后不重复执行旧命令。

## 第 5A 轮任务契约（2026-08-11）

本轮从干净提交 `4a1e1fa` 开始，只交付默认关闭、可离线验证的真实飞书 provisioning 与 live smoke
证据工具；不修改 Dify 检索、不访问飞书/Dify 管理页、不读取或搜索任何本机 profile、不发起网络，
也不把 Fake 结果冒充真实平台证据。

当前真实阻塞冻结如下：飞书专用 profile 尚未 provision；运行时依赖的 app、identity 与可选内部群
binding 没有受控建立入口；官方 SDK 的阻塞 `start()` 没有公开 stop 或首次连接成功回调，因此进程存活
不能证明连接成功；现有 runbook 也没有专用 live gate、限时父进程监督、脱敏证据文件与消息 challenge
关联入口。

本轮实现边界：

- 所有 provision/live 动作同时要求 `FEISHU_LIVE_VERIFY_ENABLED=true` 与显式专用 mode；默认、缺字段、
  非 `feishu_worker` 环境以及普通 Web/formal import 均不得读取 App Secret/数据库设置，也不得构造 SDK、
  HTTP、WebSocket 或子进程。
- 执行者只能显式使用精确的 `.env.task011a.local` 作为 `uv --env-file` 参数；工具不搜索、不打开、不复制
  profile。CLI 与 evidence 只允许固定状态码、计数、migration revision 和 SHA-256 关联值，禁止保存或输出
  App Secret、token、外部 tenant/user/chat/message ID、原始事件/响应/URL和个人路径。
- evidence 只能写入仓库已忽略的固定本机目录，使用严格 Schema、固定文件名、原子替换、大小上限与
  本机文件权限边界；禁用路径和默认测试不创建 evidence、不访问数据库或网络。
- provisioning 以单事务 create-once/exact-idempotent/mismatch-fail-closed 建立 app、identity 与可选内部群
  binding；只接受已存在、active、同租户且 classification 为 S1 的内部 tenant/user/scope，不覆盖、
  rewire、扩权、猜测或删除映射。外部 `tenant_key/open_id/chat_id/bot_open_id` 只能由执行者在 ignored
  profile 中按格式提供；工具仅在内存校验并对证据做 SHA-256 关联。
- preflight 必须验证 migration head=`0009_task011a_delivery_app_idx`、runtime 最小 grants、目标 mapping
  精确 active 以及 outbound kill-switch。connection smoke 只允许 `FEISHU_OUTBOUND_ENABLED=false`，由
  父进程限时监督并终止；子进程提前失败返回固定失败码，限时内仍存活只能返回 `INCONCLUSIVE`，不得读取
  SDK 私有属性、提高日志级别或声明已连接。
- message evidence 使用单聊和内部群 `@` 各自唯一 challenge 的 SHA-256 关联 PostgreSQL 已提交事实，
  要求每个 challenge 恰好一个 accepted ingress、formal Command 与 initial card binding，并验证同一卡片
  单调到 final、delivery attempts 追加有序；事实计数不唯一、非内部群、非 final 或不一致均 fail closed。
- 回滚固定顺序为停止独立 worker 进程、保持 outbound=false、再由受控 provisioning mode 精确 disable
  已绑定映射；不删除事实、不修改飞书权限/版本、不创建群、不发送猜测目标消息，也不调用 SDK 私有 stop。
- 离线回归使用可注入 Fake DB/SDK/HTTP/subprocess/时钟，覆盖 gate 不读取凭据、错误 mode、mapping
  mismatch/replay、事务回滚、超时/子进程异常/连接 inconclusive、消息证据正反例、evidence 大小/路径与
  输出脱敏。无真实 profile 不使默认测试失败，固定记录 `FEISHU_PROFILE_NOT_PROVISIONED`。

本轮完成门禁为 Ruff、mypy、相关离线 pytest、默认全量 pytest、完整 diff 与凭据模式扫描；真实 profile、
真实 PostgreSQL provisioning、真实连接和消息 E2E 均留待独立 Review 后的受控执行。TASK 保持
`in_progress`，不更新 `MASTER_PLAN.md`。

另登记独立实页 P1（不在本轮修复）：自然问法“这个影像体验评测项目的建设目标是什么？”当前无
citation；增加“从已批准知识库检索并概括”后，同一 `general_qa` 命中 2 条《影像体验打分模型建立.md》。
当前草稿节点 10 的 Dataset/召回设置须在发布前单独复核与修复，提示词技巧不作为验收证据。

## 第 5B 轮任务契约（2026-08-11）

本轮从干净提交 `62f2199` 开始，只修复知识检索自然问法鲁棒性的离线契约、确定性 Code artifact、
可导出 Chatflow 蓝图和质量矩阵；不读取或搜索任何 profile，不联网，不访问或修改 Dify/飞书管理页，
不发布草稿，不改真实 Dataset，也不修改 Dify 检索之外的业务路径。

背景事实原样冻结：实页中两次均通过 formal envelope 且 `route=general_qa`；自然问法“这个影像体验评测
项目的建设目标是什么？”在 node10 零 citation，而“请从已批准知识库检索并概括：这个影像体验评测项目
的建设目标是什么？”命中同一目标 Dataset 的 2 条《影像体验打分模型建立.md》。node10 当前直接使用
`02.user_query`，草稿面板 Dataset/召回配置发布前仍需实页复核。第二种提示前缀或 Fake 命中均不得冒充
问题已经修复。

本轮冻结以下实现边界：

- 只在 `route=knowledge` 后、`10_正式知识检索` 前新增稳定节点 ID `5000000000009`、标题
  `09_知识检索查询准备`。知识边改为 `03→09→10→11→12→99A`；工具与澄清路径不变，完整图为
  15 个节点、14 条边，导出蓝图版本提升为 `task005c-chatflow-blueprint.v2`。
- 09 只读取 02 已从受控 envelope 提取并验证的 `user_query` 与 `intent`，且只接受
  `general_qa/rule_query`。node10 的 query 只绑定 09 的 `retrieval_query`；node11 的问题仍绑定 02 的
  原始 `user_query`，检索扩展词不得污染最终回答、意图或公开事实。
- 输入执行 Unicode NFKC、空白规范化和严格空值/长度/UTF-8 大小/control character/保留 envelope marker/
  prompt-injection marker 检查。普通未知知识问题不因没有 alias 被拒绝，只添加受控通用域锚点。
- 输出严格固定为 `schemaVersion/original_query_sha256/retrieval_query/applied_aliases`；不得输出 envelope、
  `turnRef`、凭据、路径、Citation、分数或业务结论。SHA-256 只关联规范化后的原始问题。
- `retrieval_query` 保留问题核心，只追加稳定去重的“已批准知识库/影像体验评测”域锚点和小型 alias
  词表。alias 仅覆盖建设目标/项目目标、AG23/基础档位、规则/公式/权重/阈值与 KEP/KEI 同义表达，
  不改变问题对象、数字、规则或意图，不创造事实；输出长度和 alias 数量有界。
- 离线质量矩阵至少覆盖上述失败原句、成功前缀句、同义改写、简短口语、AG23、规则来源、无 alias
  一般问法、control marker 和超长反例。前两种问法必须生成相同核心 `retrieval_query`，证明不依赖用户
  提示技巧；该词法/契约证据不能证明真实 Dataset 已命中。
- Dataset ID、Citation 与正式边界保持不变：Citation 仍只来自 `retriever_resources`；模型不得生成分数；
  无 Citation 继续返回 `insufficient`。真实 node10 Dataset binding、召回参数、自然问法 citation 与结果
  质量继续作为后续受控实页矩阵，不在本轮声明通过。

回滚只需从蓝图移除 09、恢复 `03→10` 与 node10 原 selector；本轮不对企业草稿或 Dataset 执行任何变更。
完成门禁为确定性导出、Ruff、mypy、相关 contracts/Dify tests、默认全量、完整 diff 与敏感信息扫描；
TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

## 第 5C 轮任务契约（2026-08-11）

本轮从干净提交 `8d6ba6c` 开始，只修正仓库内 node09 的非密钥确定性检索 query 语义及对应 fixture、
契约测试和文档；不访问 Dify/飞书管理页，不读取或搜索 profile/凭据，不发起外部网络，不发布草稿，
不修改 Dataset、运行时代码或飞书代码。

Review 对话取得的真实未发布草稿证据冻结如下：node09 已插入，代码语法与运行均为 `SUCCESS`；node10
query 已绑定 `09.retrieval_query`，Dataset 仍为正式“影像体验测试数据库/高质量·混合检索”，node11
仍使用 `02.user_query`。自然问法与历史带“请从已批准知识库检索并概括：”前缀的问法，经 Round 5B
node09 都生成“这个影像体验评测项目的建设目标是什么? 已批准知识库 项目目标 项目建设目的”；node10
两次均为 `SUCCESS` 但 `result=[]`，最终 `insufficient`。因此 Round 5B“剥离历史有效检索动作前缀、仅
保留域锚点”的假设已被真实环境证伪；草稿没有发布。

Round 5C 冻结以下修复边界：

- node09 继续只用 Python 标准库，只接收 node02 已验证的 `user_query/intent`，且只允许
  `general_qa/rule_query`；四字段 `knowledge-query-preparation.v1` 输出、规范化原问题 SHA-256、严格
  Schema 和 fail-closed 边界不变。
- `retrieval_query` 固定且只固定一次以服务端拥有的“请从已批准知识库检索并概括：”动作锚点开头，
  随后是清洗后的问题核心、缺失时补充的“影像体验评测”域锚点与有界 alias。用户原文有零个、一个或
  多个同义前缀都先剥离再统一重建；不得重复前缀，也不得把用户可控系统指令、envelope、`turnRef`、
  page context、路径或凭据传入检索。
- node10 仍只绑定 `09.retrieval_query`；node11 仍只使用 `02.user_query`。扩展词不进入公开回答；Dataset
  ID、15 节点/14 边、工具/澄清分支、Citation 来源与无 Citation 时 `insufficient` 的门禁均不改变。
- 离线回归必须证明自然问法与带前缀问法生成完全相同且以固定动作锚点开头的 query，并覆盖
  `rule_query`、英文/标点/NFKC、重复前缀、空核心、control marker、prompt injection、敏感 marker、
  长度边界和严格输出字段。

完成门禁为相关 Ruff/mypy、两个契约测试文件、默认全量 pytest、确定性 artifact 导出、完整 diff、UTF-8/
空白与敏感信息检查。本轮只证明离线语义已修正；真实 Dify 仍须在独立 Review 后重写 node09 并复测
自然问法、历史前缀问法、Citation 与答案质量，不能声明已经命中、发布或完成 TASK。`MASTER_PLAN.md`
保持不变。

## 第 5D 轮任务契约（2026-08-11）

本轮从干净提交 `3e6c2ed` 开始，只修正仓库内 node09 的 `project_goal` 检索扩展及对应 fixture、测试和
文档；不访问 Dify/飞书页面，不读取或搜索 profile/凭据，不联网，不发布草稿，不改变运行时、飞书代码、
外部配置或 Dataset。

Review 对话在未发布草稿与正式 Dataset“召回测试”取得的真实证据冻结如下：

- Round 5C artifact 已原样写入 node09。自然建设目标问法生成“请从已批准知识库检索并概括： 这个影像
  体验评测项目的建设目标是什么? 项目目标 项目建设目的”；node09 为 `SUCCESS`，但 node10 仍
  `result=[]`，最终 `insufficient`。
- 同一正式 Dataset/高质量·混合检索中，历史精确 query“请从已批准知识库检索并概括：这个影像体验
  评测项目的建设目标是什么？”命中 1 个目标段落，score `1.00`。
- 仅改为空格与 NFKC 后 ASCII 问号、且不追加 alias 的 query“请从已批准知识库检索并概括： 这个影像
  体验评测项目的建设目标是什么?”同样命中 1 个目标段落，score `1.00`。

因此当前证据已把空格、动作锚点和 NFKC 问号排除为根因，并把 Round 5C 的 `project_goal` 追加串
“项目目标 项目建设目的”隔离为混合检索降质来源。Round 5D 冻结以下最小修复：

- 保留固定动作锚点、重复用户前缀折叠、NFKC/空白规范化、安全 marker、fail-closed、四字段输出、
  原问题 SHA-256、`knowledge-query-preparation.v1` Schema、Dataset、15 节点/14 边及 node10/node11
  selector 全部不变。
- 建设目标、项目目的和口语化项目目标问题不再应用或输出 `project_goal` alias；`retrieval_query` 精确为
  “固定动作锚点 + 清洗后的问题核心”，`applied_aliases=[]`，不得补“项目目标/项目建设目的”或额外域词。
- Schema 为兼容仍保留 `project_goal` 枚举值，但 Round 5D node09 不产生该值。其余
  `ag23_base_tier/base_tier/rule_source/formula_weight_threshold/kep_kei` 扩展保持不变；这不证明 AG23
  知识检索已通过，也不改变 AG23 正式 deterministic 业务能力边界。
- 质量矩阵与测试必须冻结自然问法、历史前缀问法、项目目的和短口语四类零扩展；前两者生成完全相同、
  与上述真实命中格式一致的 query，并显式拒绝“项目目标 项目建设目的”等追加串。其余安全、alias、
  长度和严格输出回归不得退化。

本轮完成门禁为确定性 artifact 导出、相关 Ruff/mypy、两个 Dify contract 文件、默认全量 pytest、完整
diff、严格 UTF-8/JSON/空白与敏感信息扫描。本轮不声明真实端到端已经修复；独立 Review 通过后仍须把
artifact 写回未发布草稿，复测两种建设目标问法的 node10 Citation 和最终答案，并专项验证其余知识
alias。TASK 保持 `in_progress`，`MASTER_PLAN.md` 不变。

## 第 5E 轮任务契约（2026-08-11）

本轮从干净提交 `fdba185` 开始，只修正仓库内 node09 到 node11 的非密钥 Dify 问题语义契约、生成物、
fixture、测试与文档；不访问 Dify/飞书页面，不读取或搜索 profile/凭据，不联网，不发布草稿，不改变
Dataset、节点/边数量、工具/澄清分支、运行时代码或飞书代码。

Review 对话在真实未发布草稿取得的证据冻结如下：Round 5D artifact 写回后，自然问法“这个影像体验
评测项目的建设目标是什么？”已在 node09/node10 成功，并得到 `formal status=ok`、完整公开答案和正式
Citation；带历史检索前缀的等价问法也生成完全相同的 `retrieval_query`，node10 非空且 UI 显示
Citation，但最终为 `insufficient`。node12 证据显示 node11 输出含 `<think>` 标记，并因 node11 仍绑定
02 的原始 `user_query` 而把“请从已批准知识库检索并概括”元指令错误纳入回答语义。检索已修复，当前
缺陷是回答问题 selector 仍读取含元指令的原文；草稿未发布。

Round 5E 冻结以下最小修复：

- node09 wire contract 显式升级为 `knowledge-query-preparation.v2`，严格输出五字段
  `schemaVersion/original_query_sha256/retrieval_query/answer_query/applied_aliases`。`answer_query` 是
  NFKC/空白规范化并剥离零个、一个或多个安全检索前缀后的问题核心，独立限制为 1,000 字符和 3,000
  UTF-8 bytes；空核心、控制标记、prompt injection、敏感 marker 或越界均 fail closed。
- `answer_query` 不得包含服务端检索动作锚点、alias、envelope、`turnRef`、page context、路径、凭据或
  用户可控系统指令。自然问法和带一个/多个安全前缀问法的 `answer_query/retrieval_query` 分别完全
  相同；`original_query_sha256` 仍散列规范化后的完整原问题，因此两者 SHA-256 不同。
- node10 继续只绑定 `09.retrieval_query`；node11 的问题 selector 精确改为 `09.answer_query`，不得再
  绑定 `02.user_query` 或 `retrieval_query`。公开回答仍只基于原问题核心和 node10 Context，检索动作
  锚点与扩展词不能暴露给用户。
- 可导出蓝图显式升级为 `task005c-chatflow-blueprint.v3`；Dataset、15 节点/14 边、稳定节点 ID、边、
  node10 Context、工具/澄清分支、Direct Reply、Citation 来源及无 Citation 时 `insufficient` 均不变。
- Pydantic、JSON Schema、导出脚本、blueprint artifact、质量矩阵和严格 contract tests 同步版本。矩阵
  覆盖自然/历史前缀/重复前缀、项目目标零扩展与混合触发、普通 alias、`rule_query`、英文/标点/NFKC、
  空核心、控制标记、prompt injection、敏感 marker、字符/UTF-8 长度和精确五字段输出。

本轮完成门禁为确定性 artifact 导出、相关 Ruff/mypy、query preparation/formal artifact tests、默认
全量 pytest、完整 diff、严格 UTF-8/JSON/空白与敏感信息扫描。该轮随后已通过独立 Review；未发布草稿
也已在第 5F 轮添加 `answer_query` 输出变量、重绑 node11 并完成自然/带前缀问法受控复测。该证据不等于
发布或 TASK done，`MASTER_PLAN.md` 保持不变。

## 第 1 轮实施与验证记录（2026-08-11）

实施基线为规划提交 `27a70b1`（父提交 `aa7902d`），分支为
`codex/task-011a-feishu-mvp`。本轮只交付离线接收与幂等入站纵向切片：

- 冻结官方 SDK typed object 经可注入 marshaller 到安全规范化 DTO、再到严格领域契约的 v2.0
  `im.message.receive_v1` 边界；未来官方接线使用 `lark.JSON.marshal`，Fake 离线处理普通属性对象；`header.token`
  和 SDK-only 字段绝不进入领域 DTO、日志、审计或 Schema；
  同步身份键、脱敏审计、公开卡片投影和 AG23 服务端候选解析契约；没有 HTTP webhook、验签解密或真实卡片发送；
- 新增 migration `0007_task011a_feishu_inbound`，以 PostgreSQL 唯一约束保存
  `event_id` 传输幂等、`message_id` 业务幂等、服务端应用/身份/内部群映射、处理状态及 formal 绑定；
  应用与身份映射查询均要求业务 `TenantRow.status=active`，运行时角色只能读取权威映射；
- Fake SDK 入口在不加载凭据、不发起飞书网络的前提下完成严格校验、脱敏持久化、
  Conversation 确保和 Command 提交/复用；Dify、评分和卡片投影均不在回调内执行；
- 覆盖官方字段类型/可选字段和群 @ 规范化、未知安全字段 fail-closed、单聊、内部群明确 @、
  未知应用/身份、跨租户、bot/app sender、未 @、非法版本/类型、禁用业务租户、顺序及并发
  event/message 重放、进程重启后重放、事务回滚，以及真实 UoW 持久化后的 3 秒超时回滚与重试；
- AG23 只允许服务端授权候选集合产生唯一运行绑定，零/多候选返回澄清；契约不接受用户提供的运行 UUID。

验证结果：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run ruff check --no-cache .` | 0 | 全部通过 |
| `uv run mypy apps src tests scripts` | 0 | 133 个源文件无问题 |
| `uv run pytest -q` | 0 | 532 passed，87 skipped；默认零飞书网络 |
| `uv run pytest tests/contracts/test_feishu_contracts.py tests/contracts/test_feishu_artifacts.py tests/api/test_feishu_fake_adapter.py -q` | 0 | 22 passed；包含无 `to_dict()` 的嵌套 SDK 属性对象、可注入 marshaller、`message.create_time: int`、可选官方字段、群 @ 与未知安全字段拒绝 |
| `uv run --env-file <controlled-postgres-profile> pytest tests/database/test_feishu_inbound.py tests/database/test_schema_and_security.py -q` | 未执行 | 当前 revision 的 11 个飞书 PostgreSQL 用例（含禁用 tenant、真实 UoW 超时回滚/重试）待受控 profile 可用后执行；不沿用复审前 18 passed 结果 |
| `uv run --env-file <controlled-postgres-profile> python scripts/verify_task011a_migrations.py roundtrip` | 未执行（当时） | 第 4 轮新增专用 fail-closed 入口替代测试 profile 下的裸 Alembic；当前 migration 已移除 3 处 `if_exists=True` |

正式 Web OpenAPI 和前端 TypeScript contracts 未改变，因此本轮不运行前端生成、lint、test 或 build。
未访问飞书/Dify 管理页，未发起真实飞书网络，未实现 SDK 运行时接线、异步卡片发送/重试或真实 smoke。
本记录不把 TASK-011A 标记为 done，也不更新 `MASTER_PLAN.md` 完成状态。

## 第 2 轮实施与验证记录（2026-08-11）

本轮在第 1 轮提交 `9a07706` 之上实现离线出站投影与可靠投递纵向切片：

- migration `0008_task011a_feishu_outbound` 保存每个 accepted ingress/command 的唯一初始 reply/card 绑定、稳定 UUID、投影版本、最后 public-event 游标、单调 stage、租约、尝试、重试时间、终态失败和 append-only 脱敏审计；runtime 无 DELETE 权限。
- projector 只从 PostgreSQL 已提交 formal public event 与 S1 已授权 assistant snapshot 构建 `queued/understanding/retrieving/validating/composing/final` 公共卡片。知识答复和 AG23 都复用 formal 已授权事实；没有新公式，缺少快照时输出 `limitations` 而不猜测结果。
- dispatcher 从 callback 外独立领取，在事务外调用离线 Fake，再记录结果；初始操作固定为 reply 原消息加 interactive card，后续只更新同一应用 card。覆盖重启/并发、乱序、超时/5xx/限流、4xx、有限重试、30KB、14天、5QPS、profile 停用和敏感字段拒绝。
- 若平台成功但数据库记账前进程崩溃，只有在一小时平台幂等窗口内才自动以稳定 UUID 重试；超过窗口或最后一次尝试租约过期时均进入 `FEISHU_DELIVERY_OUTCOME_UNKNOWN` 审计终态，不自动补发初始卡片。手工 replay 仅允许 `RETRY_EXHAUSTED`，不重跑 formal Command 或评分。

本轮验证记录：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `UV_CACHE_DIR=.uv-cache-task011a uv run pytest -p no:cacheprovider tests/api/test_feishu_outbound.py tests/contracts/test_feishu_contracts.py tests/contracts/test_feishu_artifacts.py tests/baseline/test_project_baseline.py tests/database/test_feishu_outbound.py tests/database/test_schema_and_security.py -q` | 0 | 27 passed, 9 skipped；默认零飞书网络；PostgreSQL 用例因 profile 未启用跳过 |
| `UV_CACHE_DIR=.uv-cache-task011a uv run ruff check --no-cache …` | 0 | 本轮相关代码、migration 与测试通过 |
| `UV_CACHE_DIR=.uv-cache-task011a uv run mypy apps src tests scripts` | 0 | 139 个源文件无问题 |
| `UV_CACHE_DIR=.uv-cache-task011a uv run pytest -p no:cacheprovider --basetemp .tmp-task011a -q` | 0 | 540 passed, 91 skipped；默认零飞书网络。系统默认临时目录无写入权限时仅把 pytest 临时目录定向到工作树；测试集不变 |

真实 PostgreSQL/profile 与 migration `upgrade -> downgrade 0007_task011a_feishu_inbound -> upgrade` 未执行：本开发对话未读取或启用受控 profile；本轮新增的 PostgreSQL 回归已以 `postgres` 标记写入，待受控环境按当前 revision 单独执行。未访问飞书/Dify 管理页，未读取真实凭据，未发起真实平台网络；本记录不把 TASK-011A 标记为 done，也不更新 `MASTER_PLAN.md`。

## 第 3 轮实施与验证记录（2026-08-11）

本轮从第 2 轮独立 Review 通过提交 `b9f2eae` 开始，实现默认关闭的官方 SDK 长连接与出站适配器运行时；未访问企业管理页、未读取真实 profile/凭据，也未连接飞书或 Dify：

- 正式依赖精确锁定为非 yanked、非 pre-release 的 `lark-oapi==1.7.1`；`uv.lock` 同步锁定其依赖，并按 SDK `<16` 约束把 `websockets` 从 `17.0.1` 收敛到 `15.0.1`。官方 v1.7.1 源码形状核对覆盖 `EventDispatcherHandler.builder("", "")`、唯一 p2 `im.message.receive_v1` 注册、`lark.JSON.marshal`、阻塞 `ws.Client.start()`、默认自动重连、reply body 的 `content/msg_type/reply_in_thread/uuid`、patch body，以及 callback 异常返回 500 的语义。
- 独立 `feishu_worker` 入口采用 `APP_ENV=feishu_worker` 与 `FEISHU_WORKER_ENABLED=true` 双门禁；只有双门禁通过后才读取 App ID/Secret/DB。禁用、缺字段、连接数不在 `1..50` 均 fail closed；settings、异常与 CLI 输出固定脱敏，整个 database 在 repr/str 中为 `[REDACTED]`。Web/formal 默认 import 不加载 SDK、不读取飞书凭据或构造客户端。
- 官方同步 callback 经独立 asyncio 线程桥接到既有 `FeishuIngressService`，不在 SDK event loop 内执行 `asyncio.run`。`accepted/replayed/ignored/rejected` 正常返回；超时、retry 或内部错误只抛固定 `FEISHU_CALLBACK_RETRY`。WS/REST SDK 日志均固定为 `ERROR`，禁止使用会记录 raw payload/连接 URL 的 `DEBUG/INFO`。
- 每进程只构造一个 WS client，不调用私有 `_disconnect`。supervisor 同时监视阻塞 WS 生命周期与 PostgreSQL 出站 Future；后台投影/投递异常会使独立进程以固定 `FEISHU_OUTBOUND_WORKER_FAILED` 退出，停止继续接收入站，不能静默死亡。
- 有界自主 worker 只从已提交 PostgreSQL ingress、已有 delivery 和更新后的 formal public event 发现工作，再驱动第 2 轮 projector/dispatcher；不扫描或重跑 formal Command、Dify 或评分。业务 tenant/app binding 停用后，发现和 delivery claim 均 fail closed；重新启用仍复用持久化 command/card 事实。
- 官方出站适配器以 `asyncio.to_thread` 隔离同步 reply/patch API。初始请求回复原消息、发送 interactive card 并只使用服务端稳定 card UUID；后续只 patch PostgreSQL 已绑定的本应用 card。最终 wire JSON 重验 UTF-8 `<=30KB` 和 `update_multi=true`，response/raw/token 不进入错误或审计。授权成功 final 为绿色；completed 但无授权快照为橙色，failed 为红色，均由服务端投影事实确定，避免把无结果/失败展示成成功。
- 新增无密钥 `.env.example` 占位及 `docs/feishu/RUNBOOK.md`，冻结最小权限/唯一事件、50 连接上限、集群随机投递非广播、启动/停止、双 kill-switch、健康失败与回滚。当前只有可注入 Fake 的离线证据，不声称已建立真实连接或发送真实卡片。

本轮验证记录：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> lock --check --offline` | 0 | 50 个锁定包解析一致；`lark-oapi==1.7.1`，无 pre-release/yanked 依赖 |
| `uv --cache-dir <workspace-cache> sync --frozen` | 0 | 开发对话首次下载曾被 socket `10013` 阻断；独立 Review 随后在同一锁文件上成功检查 49 个已安装包，并确认 `.venv` 中实际版本为 `lark-oapi==1.7.1` |
| `.venv/Scripts/python -`（官方 SDK 形状 smoke） | 0 | 实际导入 `lark_oapi`，构造官方 reply/patch body 与唯一 p2 message event handler 成功；未构造网络 client、未读取凭据、未连接飞书 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy apps src tests scripts` | 0 | 148 个源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/api/test_feishu_sdk_runtime.py tests/api/test_feishu_sdk_delivery.py tests/api/test_feishu_outbound.py tests/contracts/test_feishu_contracts.py tests/contracts/test_feishu_artifacts.py tests/database/test_feishu_outbound.py tests/database/test_schema_and_security.py -q` | 0 | 58 passed，10 skipped；PostgreSQL 用例因受控 profile 未启用跳过，默认零飞书网络 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp tmp/task011a-round3-final3 -q` | 0 | 574 passed，92 skipped；默认零飞书/Dify 网络 |

本轮没有新增 migration；新增 PostgreSQL worker discovery/kill-switch 回归已以 `postgres` 标记，但真实 PostgreSQL/profile 未读取、未执行。正式 Web OpenAPI 与前端 contracts 未改变，因此未运行前端生成、lint、test 或 build。真实 SDK 安装、企业飞书权限配置、长连接、reply/patch smoke 与管理页操作均未执行，须在后续明确受控步骤完成。本记录不把 TASK-011A 标记为 done，也不更新 `MASTER_PLAN.md` 完成状态。

## 第 4 轮实施与验证记录（2026-08-11）

本轮从第 3 轮独立 Review 通过提交 `2fa602c` 开始。只使用既定受控 PostgreSQL 测试 profile
`<original-checkout>/.env.task003.local` 作为 `uv --env-file` 参数；没有打开、复制、回显或提交该文件。
飞书候选 profile 不存在，固定记录 `FEISHU_PROFILE_NOT_PROVISIONED`，未搜索其他位置、未构造网络
client、未连接飞书、未 reply/patch，也未访问飞书或 Dify 管理页。

受控 PostgreSQL 首次验证暴露并修复以下真实门禁/实现问题：

- **P1 迁移目标门禁**：既定 profile 同时包含开发迁移变量与 `TEST_DATABASE_*`，测试 profile 下裸
  Alembic 会使用开发迁移变量，不能证明目标为测试库。新增 `scripts/verify_task011a_migrations.py`，
  只接受 `check/roundtrip`，显式把 `TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_RUNTIME_ROLE`
  映射给 Alembic，并在任何 downgrade 前校验 URL 固定目标、实际 `current_database()` 与
  `host(inet_server_addr())` 无掩码 IPv4 loopback；query 仅白名单零项或唯一一项当前运行时支持的 `sslmode`，其他 query 与
  所有 fragment fail closed。默认、缺失和不匹配目标同样拒绝，输出仅固定布尔与 revision。
  TASK/RUNBOOK 不再给出该测试 profile 的裸 Alembic 命令。
- **P1 提交前恢复加固**：恢复责任现在在调用 downgrade 前设置；只要尝试过 downgrade，后续抛异常、
  revision 不符或最终 check 失败都会 best-effort `upgrade head`。原路径仍返回失败，恢复成功不会掩盖
  原失败。纯离线 mock 回归最初覆盖当时的六值 `sslmode` 白名单；Round 8A Review 后，`allow` 因既有运行时
  不支持而移出，当前回归覆盖五个运行时支持值及 `allow`/危险/重复/空/未知 query、fragment 与
  `check/roundtrip` 固定脱敏成功输出；本次
  地址契约另证明 `host(inet_server_addr())` 的纯 `127.0.0.1` 可通过而带掩码 `127.0.0.1/32`
  fail closed。本次加固未访问 profile 或数据库，不新增真实 PostgreSQL 证据。
- **误目标处置记录**：发现上述门禁前，开发库曾发生一次仅结构的 migration downgrade/upgrade。
  随后已前向恢复到 `0009_task011a_delivery_app_idx`，并验证 `DEVELOPMENT_DB_RESTORED_HEAD=true`；
  全程未查询或读取业务表数据（`DEVELOPMENT_DB_BUSINESS_DATA_READ=false`）。该事件不作为测试库证据。
- **P1 runtime 锁权限与 ORM 刷新**：delivery claim 现在只 `FOR UPDATE` 投递事实，不再请求锁定只读
  app mapping；server-side `updated_at` 更新后显式 refresh，避免 async ORM 隐式 IO。
- **P2 Schema 索引**：真实 schema 检查发现 delivery 到 app binding 的复合外键缺少子表查询索引。
  保持已提交的 `0008` 不漂移，新增 `0009_task011a_delivery_app_idx`，只增加
  `ix_feishu_card_deliveries_tenant_app`，不改变事实、状态机或 runtime grants。
- PostgreSQL 测试 seed 只用 migration engine 写权威 app/identity/group mapping；runtime role 仍无这些
  映射的写权限、无任何飞书事实 DELETE 权限。入站精确按 `event_id` 取回，public-event discovery 使用
  数据库已有时间锚点，trigger 回归按 PostgreSQL 实际 DBAPI 错误边界断言。

实际证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> sync --frozen` | 0 | 49 个已安装包与锁文件一致 |
| `uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py check` | 0 | Review 最终受控复跑：`TARGET_SAFE=true`、`ALEMBIC_CHECK=true`；initial/final revision 均为 `0009_task011a_delivery_app_idx` |
| `uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py roundtrip` | 0 | Review 最终受控复跑：`TARGET_SAFE=true`、`ROUNDTRIP=true`；initial/final revision 均为 `0009_task011a_delivery_app_idx`，实际路径为 `0009 -> 0006 -> 0009` |
| `uv run --env-file <original-checkout>/.env.task003.local pytest tests/database/test_feishu_inbound.py tests/database/test_feishu_outbound.py tests/database/test_schema_and_security.py tests/database/test_task011a_migration_verifier.py -q` | 0 | Review 最终受控 PG 定向四文件：53 passed in 17.11s；覆盖 tenant/app disable、ingress 双层幂等、超时事务回滚、discovery/claim、租约/终态 trigger、当前 schema/index、最小 runtime grants 与迁移门禁 |
| `uv run --env-file <original-checkout>/.env.task003.local pytest tests/database -q` | 1（开发阶段） | 开发阶段全 database 运行：80 passed，18 failed；18 项均因 worktree 不包含受控评分工作簿，集中在 4 个既有 scoring/formal 测试文件；该历史结果不覆盖 Review 当前 53 个定向用例全部成功的证据 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/database/test_task011a_migration_verifier.py tests/api/test_feishu_outbound.py tests/api/test_feishu_sdk_delivery.py tests/api/test_feishu_sdk_runtime.py tests/contracts/test_feishu_contracts.py tests/contracts/test_feishu_artifacts.py -q` | 0 | 82 passed；默认零网络，含专用迁移入口 28 个纯离线测试与领导离线演示矩阵；未沿用复审前计数 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy apps src tests scripts` | 0 | 150 个源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp <workspace-temp> -q` | 0 | Review 最终默认全量：602 passed，92 skipped；默认零飞书/Dify 网络 |
| `git diff --check`、0008 漂移检查、变更文件凭据/个人路径扫描 | 0 | whitespace 正常；`0008` 未改变；当前 head 为 `0009_task011a_delivery_app_idx`；未发现真实凭据或个人绝对路径 |

离线领导演示矩阵覆盖知识成功、AG23 唯一/零/多候选、失败/无结果颜色、单聊、内部群明确 `@`、
重放/乱序/重启、停用/恢复及 Web/formal 默认路径。真实飞书消息 E2E、群内实际可见性和连接 smoke
因 `FEISHU_PROFILE_NOT_PROVISIONED` 未执行；Fake 证据不冒充真实平台证据。正式 Web OpenAPI 与前端
contracts 未改变，因此不运行前端生成、lint、test 或 build。

本轮不把 TASK-011A 标记为 done，也不更新 `MASTER_PLAN.md`；真实飞书受控 profile、权限核验、
长连接 smoke 与专用消息 E2E 仍是完成门禁。

## 第 5A 轮实施与验证记录（2026-08-11）

本轮从干净提交 `4a1e1fa` 开始，实现默认关闭的 provisioning/live smoke evidence 工具与离线回归。
开发期间未检查、打开或搜索任何 profile，未读取凭据、未构造真实 SDK/HTTP/WS 连接、未访问飞书或
Dify 管理页，也未修改外部应用：

- 新增外层 `run_feishu_live_verify.py`，只认精确 `.env.task011a.local`，运行时只检查该固定路径是否为
  非 symlink 普通文件且被 Git ignore，不读取内容；不存在固定输出 `FEISHU_PROFILE_NOT_PROVISIONED`。
  内层 verifier 继续要求 `APP_ENV=feishu_worker`、`FEISHU_LIVE_VERIFY_ENABLED=true`、profile marker 与
  专用 mode 四项精确匹配。所有子进程 stdout/stderr 都被收窄为 mode 对应的单个固定状态码。
- 新增事务式 PostgreSQL provisioning adapter：owner/migration 角色只对已存在、active、同 tenant、
  S1 scope 的内部 tenant/user/scope 建立 app、identity 与可选内部群 mapping；create-once、全字段
  exact-idempotent，任一 mismatch/disabled/并发冲突整体 fail closed。disable 只精确标记 mapping，
  可在内部目标后续停用时继续作为 kill-switch，绝不 delete/rewire，也不修改 runtime grants。
- 外层 launcher 在启动 `uv --env-file .env.task011a.local` 前大小写不敏感地清除 ambient
  `APP_/FEISHU_/DB_/DATABASE_/POSTGRES_/PG*/TEST_DATABASE_`、其他项目应用变量、全部 `UV_*` 环境覆盖及 Python 路径注入；父
  PowerShell/服务管理器的 sentinel mode、Secret、target ID 或数据库 URL 不会传入内层，唯一配置源仍是
  精确、ignored、非 symlink 的 task011a profile。
- preflight 精确验证 head `0009_task011a_delivery_app_idx`、内部目标、active mapping、当前 runtime role、
  outbound=false，以及 6 张飞书表的全部 7 种 PostgreSQL table privileges，共 42 项最小 grant/拒绝项；
  `TRUNCATE/REFERENCES/TRIGGER` 与既有 DELETE 等未授权权限均必须为 false。connection smoke 只有 preflight 通过后
  才启动现有 worker 子进程，`1..60` 秒父进程监督并公开 terminate/kill；提前退出为 failed，持续存活
  只能是 `FEISHU_CONNECTION_INCONCLUSIVE`，没有 SDK 私有属性/stop 或 INFO/DEBUG 日志取证。
- 可选 bot-info 路径只有 provision mode、bot ID 缺失且
  `FEISHU_PROVISION_FETCH_BOT_INFO=true` 时才读取 Secret；tenant token 与官方 bot info raw response
  仅留在 HTTP adapter 内存，不写日志/evidence。默认路径由 operator 在 ignored profile 提供格式校验后的
  外部 ID，不申请通讯录/群全量权限，不发送消息或修改应用。
- message evidence 使用两个不同 nonce、严格 UTC issued-at 与 `30..900` 秒窗口生成 challenge hash；只读
  issued-at 之后 `command_submitted/accepted/text` 的 PostgreSQL 事实，并要求 active exact internal chat
  binding。单聊和内部群明确 `@` 各恰好一个 ingress、formal Job/Command、initial card 与 final/delivered
  delivery；每条 passed delivery 必须有成功 initial 后投影版本严格更高的成功 update，最后成功 attempt
  必须是与 final 版本一致的 update。重复新消息、旧 challenge、伪 update、非 final、多事实或不一致均
  固定失败，不重跑 Command/Dify/评分。
- 新增严格 `task011a.feishu-live.v1` Pydantic/JSON Schema。evidence 只允许 mode、固定状态、revision、
  计数与 SHA-256，最大 8 KiB，只写 Git ignored 的 `tests/artifacts/task011a-live/` 固定文件，原子替换并
  设置本机 owner-only mode；App Secret、token、tenant/open/chat/message 原值、原始事件/响应/URL、
  正文和个人路径不在 Schema 中。`.env.example` 与 RUNBOOK 同步了 provisioning、preflight、连接
  inconclusive、消息 challenge、回滚和领导演示顺序。

验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_feishu_contracts.py` | 0 | 生成 8 份确定性飞书 Schema，新增 `live-evidence.schema.json` |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy apps src tests scripts` | 0 | 158 个源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest tests/api/test_feishu_live_verify.py tests/contracts/test_feishu_artifacts.py tests/database/test_feishu_live_provisioning.py -q` | 0 | 34 passed，3 skipped；Fake DB/HTTP/subprocess/时钟覆盖 gate、ambient 环境清洗、exact replay/mismatch、事务回滚、连接失败/超时/inconclusive、initial-to-update 消息证据正反例、42 项 grant 与输出脱敏；3 个真实 PG 用例因未启用 profile 安全跳过 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <完整飞书离线定向> -q` | 0 | 90 passed，24 skipped；默认零飞书网络，PG 用例未启用 profile |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -q` | 0 | 634 passed，95 skipped；默认 Web/formal 与全仓回归不受影响 |
| `git diff --check` 与固定 14 个变更文件的离线空白/凭据/个人路径扫描 | 0 | 无尾随空白、缺失末尾换行、个人绝对路径、私钥、非 synthetic URL 凭据或非空示例密钥 |

独立 Review 复审修复了三项 P1：ambient environment 覆盖精确 profile、缺少 `update_card` 仍可伪装
final、以及 table privilege 检查未覆盖 `TRUNCATE/REFERENCES/TRIGGER`。修复后 Review 独立门禁为：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv run --no-sync mypy apps src tests scripts` | 0 | 158 个源文件无问题 |
| `uv run --no-sync pytest tests/api/test_feishu_live_verify.py tests/contracts/test_feishu_artifacts.py tests/database/test_feishu_live_provisioning.py -q` | 0 | 34 passed，3 skipped |
| `uv run --no-sync pytest -q` | 0 | 634 passed，95 skipped |
| `uv run --no-sync --env-file <original-checkout>/.env.task003.local pytest tests/database/test_feishu_live_provisioning.py -q` | 0 | 7 passed；真实 PostgreSQL 覆盖事务式 provision/replay/mismatch/disable、head/mapping 与 42 项 runtime grant，以及消息证据 fail-closed |
| `uv run --no-sync python scripts/run_feishu_live_verify.py preflight` | 非零 | 固定输出 `FEISHU_PROFILE_NOT_PROVISIONED`；未创建 DB/SDK/HTTP/WS 或 evidence |

本轮没有 migration、OpenAPI 或前端 contract 变化，因此未运行前端生成/lint/test/build。真实 PostgreSQL
provisioning/preflight、真实 bot-info、长连接和消息 E2E 均未执行；沿用已批准事实固定记录
`FEISHU_PROFILE_NOT_PROVISIONED`，本轮没有为了确认该事实而访问本机 profile，也不把 Fake/子进程存活
冒充真实平台证据。TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

独立未完成 P1 仍单列：自然问法“这个影像体验评测项目的建设目标是什么？”无 citation，而增加“从已批准
知识库检索并概括”后同一 `general_qa` 命中 2 条《影像体验打分模型建立.md》；草稿节点 10 的
Dataset/召回配置须发布前由后续独立任务复核，提示词技巧不是验收或修复。

## 第 5B 轮实施与验证记录（2026-08-11）

本轮从干净提交 `62f2199` 开始，只实施知识检索自然问法鲁棒性的离线契约与目标蓝图。实页背景事实
保持不变：两次均通过 formal envelope 且 `route=general_qa`；自然问法“这个影像体验评测项目的建设目标
是什么？”在 node10 零 citation，而“请从已批准知识库检索并概括：这个影像体验评测项目的建设目标是
什么？”命中同一目标 Dataset 的 2 条《影像体验打分模型建立.md》。node10 当前仍直接使用
`02.user_query`，草稿面板 Dataset/召回配置发布前仍需实页复核。本轮没有修改或发布企业草稿，不能把
提示前缀、词法矩阵或 Fake 当作真实 Dataset 命中证据。

实施结果：

- 新增严格 `knowledge-query-preparation.v1` Pydantic/JSON Schema，wire 只允许
  `schemaVersion/original_query_sha256/retrieval_query/applied_aliases`；不允许 envelope、`turnRef`、
  Citation、分数、路径、凭据或业务结论。
- 新增仅标准库的 `task011a_knowledge_query_preparer.py`。它只接受 02 已验证的 `user_query/intent` 与
  `general_qa/rule_query`，执行 NFKC、空白规范化、双重长度/UTF-8 上限、控制字符、保留 marker、role
  marker、中英文 prompt-injection、`turnRef`/凭据/URL/绝对路径 marker 拒绝；未知知识问题仍可使用
  通用域锚点。
- 检索 query 始终保留原问题核心，以固定顺序追加“已批准知识库/影像体验评测”和六个小型 alias；
  `project_goal` 的口语触发必须同时存在项目语境，`base_tier` 与 `ag23_base_tier` 分离，避免用户未提
  AG23 时擅自改变对象。规则来源与公式/权重/阈值同样分离，原对象和数字保留在 query 前缀。
- 可导出蓝图提升为 `task005c-chatflow-blueprint.v2`，冻结 15 节点/14 边及稳定 09 节点：
  `03→09→10`。10 只绑定 `09.retrieval_query`；11 仍绑定 `02.user_query`。Dataset ID、工具/澄清分支、
  三个 Direct Reply、Citation 与 `insufficient` 门禁均未改变。
- 质量矩阵包含 12 个固定场景：历史失败自然问法、成功前缀问法、目标同义句、简短口语、AG23、规则
  来源、公式/权重/阈值、KEP/KEI、无 alias 一般问法、prompt injection、保留 control marker 与超长
  输入。两个历史问法生成完全相同的 `retrieval_query`，但保留各自原问题 SHA-256。

验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_dify_formal_contracts.py` | 0 | 确定性生成 7 个 Dify JSON artifact；新增 query-preparation Schema，并把 blueprint 更新为 v2、15 节点/14 边 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy apps src tests scripts` | 0 | 159 个源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest tests/contracts/test_dify_formal_artifacts.py tests/contracts/test_dify_knowledge_query_preparation.py -q` | 0 | 61 passed；覆盖自包含 artifact、严格 Schema、精确 query matrix、NFKC/去重/稳定顺序、原对象/数字保留和注入/marker/长度/凭据路径拒绝 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <Dify/formal 离线定向> -q` | 0 | 216 passed；既有 QueryPlan、Citation、formal adapter、工具与公开结果边界无回归 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -q` | 0 | 661 passed，95 skipped；默认零 Dify/飞书网络，跳过项仅为未启用的受控 PostgreSQL/评分 profile |
| `git diff --check` 与固定 11 个变更文件的空白/JSON/凭据/个人路径扫描 | 0 | JSON 全部可解析；无尾随空白、缺失末尾换行、个人绝对路径、私钥、非 synthetic URL 凭据或常见 token 形态 |

本轮没有 migration、数据库事实、正式 API/OpenAPI 或前端消费 contract 变化，因此未运行 PostgreSQL、
前端生成/lint/test/build。未读取或搜索 profile，未联网，未访问或修改 Dify/飞书管理页，未发布草稿，
未修改真实 Dataset。真实 node10 Dataset binding、召回参数、两个自然问法的 Citation/答案质量以及无
Citation 继续 `insufficient`，仍须后续受控实页矩阵验证。TASK 保持 `in_progress`，不更新
`MASTER_PLAN.md`。

## 第 5C 轮实施与验证记录（2026-08-11）

本轮从干净提交 `8d6ba6c` 开始，针对 Review 提供的真实未发布草稿零召回证据，只修正 node09 的
确定性检索 query 语义及离线契约证据：

- 新增服务端固定动作锚点“请从已批准知识库检索并概括：”。node09 先从规范化用户问题开头反复剥离
  零个、一个或多个等价前缀，再把该固定锚点只加入一次，随后拼接原问题核心、缺失时补充的
  “影像体验评测”域锚点和稳定有界 alias；用户是否自行输入前缀不再改变最终 `retrieval_query`。
- `original_query_sha256` 继续绑定规范化后的完整原始问题，因此前缀问法与自然问法的检索 query 相同但
  SHA-256 不同；四字段 Schema、标准库自包含、fail-closed 输入边界与 1,200 字符上限不变。
- v2 蓝图 manifest 新增精确 `retrievalActionAnchor`，但 Dataset ID、15 节点/14 边、node10
  `09.retrieval_query` selector、node11 `02.user_query` selector、工具/澄清分支和公开 Citation 门禁均
  未改变。
- 离线测试新增英文/标点/NFKC、重复前缀、重复前缀后空核心、1,000/1,001 字符边界、英文 prompt
  injection 以及 token/Authorization/App Secret marker 回归；质量矩阵中的所有成功 query 现在都精确
  以固定动作锚点开头。

验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_dify_formal_contracts.py` | 0 | 确定性更新 Dify artifact；蓝图仍为 v2、15 节点/14 边，固定动作锚点与 node10/node11 selector 均匹配 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache <Round5C Python 文件>` | 0 | 5 个相关 Python 文件通过；开发中测试文字的全角拉丁字符曾触发 `RUF001`，已改为等价 Unicode 转义后复跑通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy <Round5C contract/source/script/tests>` | 0 | 包含本地 contract source 的正确 4 文件目标集无问题；一次遗漏该 source 的过窄 3 文件调用因模块解析为 `import-untyped` 非零，不作为最终门禁 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/contracts/test_dify_knowledge_query_preparation.py -q` | 0 | 36 passed；覆盖固定前缀、自然/带前缀等价、rule query、NFKC、重复/空核心、注入/敏感 marker、长度和严格输出 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/contracts/test_dify_formal_artifacts.py -q` | 0 | 34 passed；蓝图、Dataset、节点/边、selector 与动作锚点 manifest 一致 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider <上述两个契约文件> -q` | 0 | 70 passed |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider -q` | 0 | 670 passed，95 skipped；跳过项仅为默认未启用的 TASK-003 PostgreSQL profile 与未 provision 的批准评分来源 |
| `git diff --check` 与固定 8 个变更文件的严格 UTF-8/JSON/空白/凭据/个人路径扫描 | 0 | 8 文件均为无 BOM 的有效 UTF-8，JSON 可解析；无替换字符、尾随空白、缺失末尾换行、个人路径、私钥、URL 凭据或常见 token 形态 |

本轮没有访问、读取或搜索 profile/凭据，没有联网或访问 Dify/飞书管理页，没有修改外部草稿、Dataset、
运行时代码或飞书代码，也未执行 PostgreSQL、前端或真实 Dify 测试。上述证据只证明仓库离线语义已按
真实反证修正；固定动作锚点仍待独立 Review，并须在未发布草稿重新写入 node09 后复测两种问法、
Citation 与答案质量。不得声称已命中或已发布，TASK 保持 `in_progress`，`MASTER_PLAN.md` 不变。

## 第 5D 轮实施与验证记录（2026-08-11）

本轮从干净提交 `3e6c2ed` 开始，只按正式 Dataset 召回 A/B 证据移除 node09 的 `project_goal` 降质扩展：

- `project_goal` 触发词与项目语境口语识别继续作为确定性“零扩展”分类边界，但已从 `_ALIAS_RULES`
  删除；计算一次 `is_project_goal`，命中后同时跳过 domain anchor 和整个 alias 循环。建设目标、项目目的、
  短口语以及与计算规则/权重、AG23/规则来源混合的项目目标问法均不追加任何词，且
  `applied_aliases=[]`。
- 自然问法与历史带前缀问法现在都精确生成“请从已批准知识库检索并概括： 这个影像体验评测项目的
  建设目标是什么?”，与正式 Dataset 召回测试中命中 1 个目标段落、score `1.00` 的格式一致；两者原始
  问题 SHA-256 仍不同。
- `project_goal` 枚举继续保留在 Pydantic/JSON Schema 中以避免 contract 破坏，但 artifact 不产生该值。
  其余五类 alias、固定动作锚点、重复前缀折叠、NFKC、安全拒绝、长度、四字段输出和 SHA 均未改变。
- Dataset、蓝图 v2、15 节点/14 边、node10/node11 selector、运行时代码与飞书代码均无变化；确定性
  导出没有产生额外 artifact diff。
- 质量矩阵六类项目目标用例都冻结精确零扩展结果；除自然/前缀/项目目的/短口语外，新增“建设目标+
  计算规则/权重”和“项目目的+AG23/规则来源”两个混合触发 fixture，断言禁止任何追加串，并显式证明
  Schema 兼容保留 `project_goal` 枚举。其余 alias 与 fail-closed 回归继续通过。

验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_dify_formal_contracts.py` | 0 | 确定性导出成功且未产生额外 artifact 变化；Schema、Dataset、图和 selector 保持不变 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache <Round5D artifact/test>` | 0 | 2 个相关 Python 文件通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy <Round5D contract/source/script/tests>` | 0 | 4 个相关源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/contracts/test_dify_knowledge_query_preparation.py -q` | 0 | 44 passed；六类项目目标（含两个混合触发）零扩展及既有安全、alias、NFKC、长度、严格输出回归通过 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/contracts/test_dify_formal_artifacts.py -q` | 0 | 34 passed；蓝图、Dataset、节点/边、selector 与 manifest 无回归 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider <上述两个契约文件> -q` | 0 | 78 passed |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider -q` | 0 | 678 passed，95 skipped；跳过项仅为默认未启用的 TASK-003 PostgreSQL profile 与未 provision 的批准评分来源 |
| `git diff --check` 与固定 5 个变更文件的严格 UTF-8/JSON/空白/凭据/个人路径扫描 | 0 | 5 文件均为无 BOM 的有效 UTF-8，fixture JSON 可解析；无替换字符、尾随空白、缺失末尾换行、个人路径、私钥、URL 凭据或常见 token 形态 |

本轮未读取或搜索 profile/凭据，未联网或访问 Dify/飞书页面，未修改外部草稿、Dataset、配置、运行时或
飞书代码，也未执行真实 Dify、PostgreSQL 或前端测试。离线输出与 Dataset 召回 A/B 格式一致不能代替
完整 Chatflow。Round 5D 随后已通过独立 Review 并写回未发布草稿；自然问法得到正式 Citation 与 `ok`，
带历史前缀问法虽 node10 非空且有 Citation，仍因 node11 读取含元指令的 02 原文而最终
`insufficient`，由第 5E 轮继续窄修。不得声称已发布或 TASK done；TASK 保持 `in_progress`，
`MASTER_PLAN.md` 不变。

## 第 5E 轮实施与验证记录（2026-08-11）

本轮从干净提交 `fdba185` 开始，只修复 node09 到 node11 的离线契约与目标蓝图：

- `KnowledgeRetrievalQueryPreparation` 和 node09 artifact 显式升级为
  `knowledge-query-preparation.v2`。输出严格增加第五字段 `answer_query`；它只取规范化、剥离零个或
  多个安全检索前缀后的问题核心，独立执行 1,000 字符与 3,000 UTF-8 bytes 上限。Pydantic/JSON Schema
  以 `maxLength` 和 `x-maxUtf8Bytes` 同步冻结，extra 字段继续拒绝。
- `retrieval_query`、固定动作锚点、project-goal 零扩展、其余 alias 与原始完整问题 SHA-256 语义均未
  改变。自然问法与历史/重复前缀问法的 `answer_query/retrieval_query` 分别相同，SHA-256 仍不同；普通
  alias 只进入检索 query，不进入回答问题。
- 可导出蓝图升级为 `task005c-chatflow-blueprint.v3`，保持同一 Dataset、15 节点和 14 条边。node10 仍
  绑定 `09.retrieval_query`；node11 问题 selector 改为 `09.answer_query`，不再读取 02 原始
  `user_query`，Context 仍只来自 node10。
- 质量矩阵升级为 `task011a-knowledge-query-matrix.v2`，为全部成功场景冻结 `expectedAnswerQuery`；测试
  覆盖自然/历史/重复前缀、项目目标零扩展与混合触发、普通 alias、`rule_query`、NFKC/英文标点、空核心、
  control/prompt-injection/敏感 marker、字符和独立 UTF-8 边界、严格五字段 Schema 及 v3 selector。

验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_dify_formal_contracts.py` | 0 | 确定性生成 7 个 Dify JSON artifact；query preparation 为 v2 五字段，蓝图为 v3、15 节点/14 边 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache <Round5E Python 文件>` | 0 | 5 个相关 Python 文件通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy <Round5E contract/export/tests>` | 0 | 4 个相关源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/contracts/test_dify_knowledge_query_preparation.py tests/contracts/test_dify_formal_artifacts.py -q` | 0 | 80 passed；五字段、版本、selector、项目目标/alias、安全与长度回归通过 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check --no-cache .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy apps src tests scripts` | 0 | 159 个源文件无问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp <workspace-temp> -q` | 0 | 680 passed，95 skipped；默认零 Dify/飞书网络，跳过项仅为未启用 PostgreSQL profile 与未 provision 的批准评分来源 |

首次未指定 workspace cache 的 `uv run` 在初始化工作区外默认缓存时因本机 ACL 退出码 `2`，没有执行
artifact 或测试；改用仓库内既有任务缓存后上述门禁全部通过，未申请提权。正式 Web/OpenAPI、数据库、
migration、前端与飞书 contract 均未改变，因此未运行 PostgreSQL 或前端门禁。

本轮未读取或搜索 profile/凭据，未联网、访问外部页面或修改企业草稿/Dataset，也未提交或 push。独立
Review 随后复跑全仓 Ruff、159 文件 mypy 与默认全量 `680 passed，95 skipped`，确认无 P0-P3，并提交
`52cae1a`。未发布草稿的受控实页复测结果由第 5F 轮记录；不得声称已发布或 TASK done，TASK 保持
`in_progress`，`MASTER_PLAN.md` 不变。

## 第 5F 轮文档证据收口（2026-08-11）

本轮以干净提交 `52cae1a` 为基线，只记录 Review 对话取得的 Dify 未发布草稿受控验证事实，不修改
运行时代码、契约、Schema、fixture、测试、Dataset 或外部应用配置，也不把草稿验证冒充发布或飞书 E2E。

草稿配置证据：

- `09_知识检索查询准备` 的输出变量包含
  `schemaVersion/original_query_sha256/retrieval_query/applied_aliases/answer_query`；
- `10_正式知识检索` 的 query 绑定 `09.retrieval_query`；
- `11_知识解释` 的“用户问题”绑定 `09.answer_query`；
- 草稿已自动保存但未发布，已发布版本仍保持为 1 天前的版本。

受控预览证据：

| turnRef | 问法 | 结果 |
|---|---|---|
| `turn-preview-r5e-001` | “这个影像体验评测项目的建设目标是什么？” | `formal-chat-output.v1`；`assistantPayload.status=ok`；知识分支成功；具有正式引用《影像体验打分模型建立.md》 |
| `turn-preview-r5e-002` | “请从已批准知识库检索并概括：这个影像体验评测项目的建设目标是什么？” | `formal-chat-output.v1`；`assistantPayload.status=ok`；知识分支成功；同样具有正式引用《影像体验打分模型建立.md》 |

节点级证据：09 上次运行状态为 `SUCCESS`，输出 `schemaVersion=knowledge-query-preparation.v2`；
`retrieval_query` 保留服务端受控检索动作锚点并使用清洁核心问题。11 对带前缀问法
`turn-preview-r5e-002` 的上次运行状态为 `SUCCESS`，模型实际问题为清洁核心问句“这个影像体验评测
项目的建设目标是什么?”，不再把用户原文中的检索元前缀当作回答语义。自然问法由其成功 formal 输出、
相同确定性 contract 与 selector 共同支持；Round 5E 的仓库契约、草稿 selector 与两条知识问法现已形成
一致证据。

文档验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `rg -n <Round5E-v2/v3-turnRef-status-markers> docs/tasks/TASK-011A.md docs/dify/TASK-005C_CHATFLOW_BLUEPRINT.md` | 0 | 两个 turnRef、v2/v3、双 `status=ok`、草稿未发布及已发布版本未改变均可定位 |
| `rg -n <stale-Round5E-status-markers> docs/tasks/TASK-011A.md docs/dify/TASK-005C_CHATFLOW_BLUEPRINT.md` | 1（预期） | 未发现陈旧的 Round 5E 当前状态或两条新 turn 的失败结论 |
| `git diff --check` | 0 | 两份文档无空白错误 |
| 两份变更文档严格 UTF-8/BOM/替换字符/末尾换行检查 | 0 | 均为无 BOM 有效 UTF-8，无替换字符且保留末尾换行 |

该证据严格限于 Dify 草稿级受控验证：草稿未发布，已发布版本未改变，且没有完成真实飞书消息 E2E。
TASK-011A 后续门禁保留为：使用本地受控 profile 完成真实飞书单聊、内部群明确 `@机器人`、重复消息
幂等、脱敏审计及停用/恢复回滚验证；不得输出或登记 App ID、URL、token、密钥或其它凭据。TASK 继续
保持 `in_progress`，不更新 `MASTER_PLAN.md`。

## 第 5G 轮飞书发布申请证据收口（2026-08-11）

本轮以干净提交 `255c673` 为基线，只记录主 Review 对话在飞书开放平台核验的发布申请状态，不修改
运行时代码、契约、Schema、fixture、测试或 Dify 文档，也不把申请提交冒充发布成功或真实消息 E2E。

受控页面证据：

- 版本 1.0.0 的“申请线上发布”已提交；页面状态为“审核中”，提示企业管理员正在审核，当前可撤回；
- 应用类型为企业自建应用，移动端和桌面端的默认能力均为机器人；
- 事件订阅方式为长连接接收事件；
- 可用范围为所有员工；机器人不允许加入外部群，外部用户不允许与机器人单聊；
- 申请理由显示“暂无”，本轮不补造理由；
- 草稿及应用尚未上线，必须等待企业管理员审核通过；“审核中”不等于发布成功；
- 核验过程未查看、读取、复制或记录任何 Secret；本证据不登记 App ID、URL、人员身份、token、密钥或
  其它凭据。

该证据不完成真实飞书消息 E2E。后续门禁继续保留：仅通过本地受控 profile 启动独立 worker，完成真实
单聊、内部群明确 `@机器人`、重复消息幂等、脱敏审计以及停用/恢复回滚验证。管理员审核通过后仍须逐项
通过这些门禁，TASK 才能继续收口。以上为第 5G 轮当时的审核中快照，当前发布状态由第 6B 轮证据更新；
TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

## 第 6A 轮可重复全仓类型检查与非密钥质量门禁（2026-08-11）

本轮以干净提交 `f4695e7` 为基线，只修复仓库级 mypy 文件发现边界并完成离线质量门禁；不读取或搜索
任何 profile/凭据，不访问外部页面，不连接 PostgreSQL、飞书或 Dify，也不修改业务运行时、Dify 草稿、
外部配置或前端源码。

实现与诊断结果：

- `mypy .` 原先递归进入 Git 忽略的根 `tmp/task011a-*` 历史 pytest 临时目录，并因其本机 ACL 不可读而
  报 `WinError 5`。`tool.mypy.exclude` 现以仓库根锚定、同时兼容 `/` 与 `\` 的正则排除 `tmp/`，不删除
  临时目录、不修改 ACL、不提权；
- 本轮 pytest 使用的根 `.pytest-tmp-*` 同类 basetemp 也以根路径写入 `.gitignore` 和 mypy exclude；
  源码树中的同名子目录不匹配该规则，既有临时目录保持原样；
- 排除根 `tmp/` 后，`mypy .` 继续发现两份 `docs/dify/code/` 可粘贴 Dify Code 节点 artifact 的 89 个
  strict 错误。这些文档 artifact 历来不属于 `mypy apps src tests scripts` 的运行时源码范围，并由自包含
  contract tests 验证；本轮因此以根路径锚定排除 `docs/dify/code/`，没有修改其代码语义或草稿；
- 既有 `knowledge_research` 与 `apps/web` 排除保持不变。新增 TOML 解析回归实际编译所有 exclude 正则，
  同时验证 POSIX/Windows 根 `tmp/`、Dify 文档 artifact 被排除，而 `src/apps/scripts/tests`、这些源码树内
  名为 `tmp` 的子目录及普通 `docs` Python 示例均不被排除；最终 `mypy .` 检查 169 个源文件；
- 前端只运行现有 `contracts:check/lint/test/build`，没有运行 contract 生成命令，也没有产生前端 diff。

实际验证证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run --no-sync ruff check pyproject.toml tests/baseline/test_project_baseline.py` | 2（开发环境） | `uv` 默认缓存目录 ACL 拒绝访问，Ruff 未启动；随后按仓库既有约定使用工作树任务缓存，未提权 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check pyproject.toml tests/baseline/test_project_baseline.py` | 0 | 定向静态检查通过 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp .pytest-tmp-r6a-baseline tests/baseline/test_project_baseline.py -q` | 0 | 4 passed；包含 mypy 排除边界回归 |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy .` | 0 | 169 个源文件无问题；不再进入根临时目录或 Dify 文档 Code artifact |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp .pytest-tmp-r6a-feishu tests/api/test_feishu_fake_adapter.py tests/api/test_feishu_live_verify.py tests/api/test_feishu_outbound.py tests/api/test_feishu_sdk_delivery.py tests/api/test_feishu_sdk_runtime.py tests/contracts/test_feishu_artifacts.py tests/contracts/test_feishu_contracts.py tests/database/test_feishu_inbound.py tests/database/test_feishu_live_provisioning.py tests/database/test_feishu_outbound.py tests/database/test_task011a_migration_verifier.py -q` | 0 | 124 passed，19 skipped；跳过项均为未启用的受控 PostgreSQL profile，默认零外部网络 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp .pytest-tmp-r6a-full -q` | 0 | 681 passed，95 skipped；使用新的可写 basetemp，默认零外部网络 |
| `pnpm --dir apps/web contracts:check` | 0 | 已生成 contracts 与事实源一致 |
| `pnpm --dir apps/web lint` | 0 | contracts check 与 ESLint 通过，零 warning |
| `pnpm --dir apps/web test` | 0 | 6 个 test files、57 tests 通过；jsdom 输出既有 pseudo-element `getComputedStyle` 非阻断提示 |
| `pnpm --dir apps/web build` | 0 | TypeScript project build 与 Vite production build 通过，转换 3296 个模块 |
| `git diff --check` | 0 | 4 个变更文件无空白错误 |
| 4 个变更文件范围、严格 UTF-8 与新增行敏感值扫描 | 0 | 仅 TASK、临时产物 ignore、mypy 配置和基线回归变化；无 BOM、替换字符、缺失末尾换行、个人路径、URL 或凭据值 |

本轮不把 TASK-011A 标记为 done，也不更新 `MASTER_PLAN.md`。第 6A 轮执行时飞书版本 1.0.0 仍处于
企业管理员审核中、应用尚未上线；该时间点状态已由第 6B 轮新证据更新。本地受控 profile、真实单聊、
内部群明确 `@机器人`、重复消息幂等、脱敏审计和停用/恢复回滚门禁全部保留。

## 第 6B 轮发布状态证据与真实联调起点（2026-08-11）

本轮以干净提交 `652e27b` 为基线，只记录主 Review 对话取得的飞书发布状态和本地 fail-closed 起点；
不修改运行时代码、契约、测试、Dify 草稿或外部配置，不创建、读取或搜索 profile，也不访问外部网络或
数据库。

受控页面当前证据：

- 应用状态为“已启用”，页面提示“当前修改均已发布”；
- 版本 1.0.0 状态为“已发布”；
- 页面可见发布通过时间，但本记录不抄录具体人员、应用 ID、URL、token、密钥或其它凭据；
- 发布与启用只证明平台配置状态，不证明本地 worker 已连接，也不证明单聊、内部群 `@`、卡片、幂等、
  审计或回滚 E2E 已通过。

本地起点证据由 Review 仅以 `Test-Path` 和 `git check-ignore` 取得：精确 `.env.task011a.local` 不存在，
且该固定路径已被 Git ignore；检查没有读取文件内容，也没有搜索其它 profile。随后实际执行
`uv run --no-sync python scripts/run_feishu_live_verify.py preflight`，固定输出
`FEISHU_PROFILE_NOT_PROVISIONED`、退出码 `1`，符合默认 fail-closed 契约；该结果不构造 SDK/HTTP/WS
client，不访问数据库或外部网络。

下一步唯一受控顺序为：

1. 用户只在本机、已 Git ignore 的精确 `.env.task011a.local` 中自行填入获批值，不得把内容发送到聊天、
   日志或仓库；
2. 执行 `provision`，以 create-once/exact-idempotent/mismatch-fail-closed 建立受控映射；
3. 执行 `preflight`，验证 migration、active mapping、runtime role、42 项权限与 outbound kill-switch；
4. 在 `FEISHU_OUTBOUND_ENABLED=false` 下执行限时 `connection-smoke`，只接受固定成功/失败或
   `INCONCLUSIVE` 证据；
5. 受控启用独立 worker 与 outbound，保持 Web/formal API 不变；
6. 在专用单聊发送唯一 direct challenge；
7. 在专用内部群明确 `@机器人` 后发送唯一 group challenge；
8. 执行 `message-evidence`，只核验已提交事实的计数、状态、revision 与 SHA-256 关联；
9. 按 RUNBOOK 停止 worker、关闭 outbound、必要时精确 disable mapping，保留全部事实与审计完成回滚。

不得跳步、并行交换次序、猜测目标 ID 或把发布状态/Fake/进程存活冒充真实 E2E。TASK 继续保持
`in_progress`，不更新 `MASTER_PLAN.md`。

## 第 7B 轮 Onboarding 契约与第 7B-1 轮实施（2026-08-12）

本轮以干净提交 `15ca350` 为基线，解决“用户不应手工猜外部飞书 ID 或内部 UUID”的 onboarding 缺口。
用户最多只在本机填写 App ID/Secret；该 ignored profile 属于不可触碰外部状态，第 7B-1 轮禁止打开、
解析、复制、哈希、检查 mtime 或修改其内容，也禁止读取 original checkout 的 TASK-003 profile。本轮不连接
网络、数据库或真实 SDK，不运行真实 prepare/discovery/verifier。

Round 7B 冻结为三个与生产 ingress/worker 隔离的 mode：

1. `discovery-prepare`：生成两个不同的短期 challenge，并在第 7B-2 轮通过受控 bot-info 取得 bot open ID；
2. `discovery-capture`：第 7B-2 轮由父进程限时监督官方 SDK 子进程，只接收单聊与内部群明确 `@机器人`
   两条 challenge；
3. `onboarding-finalize`：第 7B-3 轮只 allowlist 导入
   `TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_URL/TEST_DATABASE_RUNTIME_ROLE` 到对应 `DB_*`，并唯一解析
   active tenant、active user、有效 active S1 permission scope，再原子填入固定 ignored profile。

三个 mode 还必须同时满足默认 false 的独立 `FEISHU_ONBOARDING_ENABLED` gate。用户仍只负责在本机填写
App ID/Secret；既有 profile 缺少该 gate 时，未来 7B-2 只能通过已验证的固定路径原子组件追加并切换精确
mode，不得要求用户手工复制其它值。

第 7B-1 轮只实现纯领域状态机、公开 evidence Schema 与本地文件安全组件：

- session 状态固定为 `prepared -> capturing -> captured -> finalized`，以及终态 `expired/conflict`；两条 nonce
  必须不同，格式为 32..64 位小写十六进制，TTL 仅允许 `30..900` 秒；
- capture 输入只接受规范化事实，不接受 raw SDK payload。app 必须精确一致，header/sender tenant 必须
  一致，两条消息必须是同一 user sender；单聊必须为 p2p，群聊必须为 group 且仅明确 mention 已批准 bot；
- 相同 observation 精确重放只增加 replay 计数；同一 challenge 的不同 observation、跨 sender/tenant、
  transport/message 指纹复用、错误 mention、过期或状态回退均固定 fail closed；
- 固定私有目录为根锚定 `/.task011a-local/`，固定 session/challenge/evidence/lock/recovery/temp 文件名。
  challenge 展示文件只含两条短期 challenge 与过期时间，不含 App ID/Secret、数据库或任何
  tenant/open/chat/bot ID；challenge 明文不得进入 tracked fixture、日志或公开 evidence；
- 公开 `task011a.feishu-onboarding.v1` evidence 只含 mode、outcome、固定 status code、计数和 SHA-256；
  私有 session schema 为 `task011a.feishu-onboarding-session.v1`，不得作为公开 artifact；
- profile 安全组件的生产路径固定，测试只能使用显式 `for_test(tmp_path)` seam。组件拒绝
  symlink/reparse point、平台可检测的非单 hardlink、超限文件、非 UTF-8、非单行 dotenv grammar、重复
  key、插值与未知托管 key；只更新 allowlist 字段，逐字节保留 App ID/Secret、注释与非托管行；
- 更新使用 O_EXCL lock、content-hash CAS、同卷 temp、flush/fsync、原子 replace，并冻结失败清理与
  recovery 状态。ACL 通过可注入 adapter 校验：当前用户、SYSTEM、Administrators 可保留；Everyone、
  Users、Authenticated Users 或未知主体具有读取/写入权限必须拒绝。Windows 无可证明实现时固定
  fail closed，不增加高风险依赖；
- session/challenge/evidence、profile temp/recovery 及两个空锁文件统一使用 ACL-aware exclusive-create
  port，最终私有 ACL 必须在写入首个 byte 前随句柄建立，禁止 write-then-chmod/DACL；POSIX 使用
  `O_CREAT|O_EXCL`、可用时 `O_NOFOLLOW`、mode `0600` 与 fsync，Windows 缺少原子私有 DACL 创建实现时
  必须在落盘前 fail closed；
- prepare 独占固定 `onboarding-session.lock`，与 `profile-update.lock` 分离。已有任一正式三文件或
  recovery/temp 时固定要求显式 recovery/reset，不得覆盖旧 session；session 始终最后替换，任一中断清理
  staged temp，已有正式文件落地时删除 session commit marker 并保留无敏感值 recovery marker。消费者必须
  校验完整 PREPARED/DISCOVERY_PREPARE/DISCOVERY_READY/PASSED bundle、challenge 与 session 一致，以及
  evidence 的 session hash 一致，不得只看文件存在；
- 第 7B-3 轮数据库解析若零候选或多候选必须 fail closed。缺少唯一 active S1 scope 时登记独立治理任务，
  禁止创建、复制或回退到 S2，禁止猜 UUID，也禁止比较业务 tenant key 与飞书 tenant key。

本轮明确不修改 models、migration、bootstrap、formal、评分、Dify、前端、生产 worker runtime、
`live_launcher.py`、SDK adapter 或 DB repository。默认测试保持零飞书网络、零数据库且不读取真实 profile。

### 第 7B-1 轮验证记录

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync ruff check .` | 0 | 全仓通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy .` | 0 | 173 个源文件无类型问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <two-onboarding-files> -q` | 0 | 46 passed；纯 synthetic profile/secret，覆盖状态机、幂等/冲突/过期、ACL secure-create-before-payload、宽泛 ACL/创建失败无残留、prepare 独立锁、旧代拒绝、两个并发 prepare、第一/第二次 replace 中断、session 最后提交与 hash 一致性，以及 dotenv/CAS/profile recovery |
| `uv --cache-dir <workspace-cache> run --no-sync pytest tests/baseline/test_project_baseline.py -q` | 0 | 5 passed；新增根锚定 `/.task011a-local/` 正反例，不误伤源码同名子目录 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider --basetemp <workspace-temp> -q` | 0 | 728 passed，95 skipped；默认零外部网络，跳过项仅为未启用的 PostgreSQL profile 与未 provision 的批准评分来源 |
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_feishu_contracts.py` 与 `tests/contracts/test_feishu_artifacts.py` | 0 | 确定性生成 9 个 Feishu Schema，artifact 漂移/凭据字段检查 2 passed |
| `git diff --check`、13 个变更文件 UTF-8/凭据/个人路径/真实 ID/URL 扫描 | 0 | 13 个文件均为无 BOM 严格 UTF-8；个人路径、URL、非 synthetic 飞书 ID 与非 synthetic 凭据赋值均为 0 |

收口时仅按授权以 `Test-Path` 和 `git check-ignore` 检查精确 `.env.task011a.local`，固定布尔结果为
`FEISHU_PROFILE_EXISTS=true`、`FEISHU_PROFILE_IGNORED=true`；未打开、解析、复制、哈希、检查 mtime 或
修改文件内容，也未检查或搜索任何其它 profile。

第 7B-2、7B-3 与 7C 均须独立 Review 后另行授权；本轮不把 TASK 标记为 done，不更新
`MASTER_PLAN.md`。本轮未改变 OpenAPI 或前端 contracts/runtime，因此不运行前端门禁。

## 第 7B-2 轮 Windows 私有 DACL 与隔离 Discovery 契约（2026-08-12）

本轮以提交 `335b89e` 为基线，只实现 Windows 私有文件安全、与生产 ingress/worker 隔离的 SDK discovery
入口及默认关闭 launcher。真实 `.env.task011a.local` 与 TASK-003 profile 均为不可触碰外部状态：实施和
测试不得打开、解析、修改、复制、哈希或检查其 mtime，不运行真实网络、数据库或 SDK，也不启动生产 worker。

冻结边界如下：

- Windows 私有目录必须由 ACL port 使用 `CreateDirectoryW` 和最终 protected DACL 原子创建；私有文件与空锁
  必须用 `CreateFileW(CREATE_NEW)` 和相同最终 DACL 在写入首个 payload byte 前创建。DACL 只允许当前用户、
  SYSTEM 与 Builtin Administrators 完全控制；owner、protected flag、ACE 类型/继承、generic/file rights
  任一不可解析即 fail closed。每条 allow ACE 都必须仅属于这三类主体且为 full-control；即使 ACE 只授予
  `WRITE_DAC/WRITE_OWNER/DELETE/execute` 而没有 data read/write 也不得忽略，所有非零 inheritance、
  propagation 与 inherit-only flags 都拒绝。所有 HANDLE、security descriptor 与 LocalAlloc 必须可靠释放；错误仅映射为
  固定状态码。POSIX 的 `O_CREAT|O_EXCL|O_NOFOLLOW(若可用)+0600` 行为保持不变；
- 已存在私有目录必须先验证 lstat/reparse、owner 与 DACL；现有 profile 的 DACL harden 是独立显式操作，固定
  路径且只改 DACL，不读取文件内容。只有 harden 后再次 inspect 成功，profile updater 才能读取并以 CAS
  更新 `FEISHU_ONBOARDING_ENABLED=true` 与精确 mode；文档不得声称该操作能抹除历史暴露；
- 新入口只接受固定命令 `profile-harden`、`discovery-prepare`、`discovery-capture`、`onboarding-status` 与
  `recover`，调用者不能传入路径。外层先以不读内容的方式验证精确 profile 存在且 Git ignored，清洗 ambient
  `APP_ENV`、`FEISHU_*`、`DB_*`、`TEST_DATABASE_*`、`UV_ENV_FILE/UV_NO_ENV_FILE` 等覆盖源；除
  `profile-harden` 必须在读取 profile 前完成 DACL 收紧外，只有 `discovery-prepare/capture` 通过精确
  `--env-file .env.task011a.local` 启动内层；`onboarding-status/recover` 同样不得装载 env-file 或 App 凭证。
  CLI stdout/stderr 只允许单一固定 `FEISHU_*` 状态码；
- `discovery-prepare` 要求 live verify gate 与独立 onboarding gate 均为 true、mode 精确、worker/outbound
  均为 false；只用 App ID/Secret 调官方 bot-info 获取 bot open ID，以 CSPRNG 生成 session ID 和两条不同
  challenge 并写入既有 generation store。不得写数据库、发送消息或启动生产 worker；
- `discovery-capture` 由父进程限时监督独立 SDK 子进程；子进程只注册 v2
  `im.message.receive_v1`，经官方 marshaller 与严格 DTO boundary 后把规范化 observation 交给 onboarding
  状态机。不得复用生产 ingestion、连接数据库、创建 Command、发送卡片或记录 raw payload；普通非挑战消息
  ACK/ignore，匹配挑战但 app/schema/event/message、user sender、header/sender tenant、p2p/group、同
  sender/tenant、群明确 bot mention 或事件窗口不满足时固定冲突并 fail closed；
- SDK 没有公开初连信号，因此只有收到合法挑战事件才能证明 discovery 连接。两条挑战完成后，capture generation
  必须复用既有私有 store 的同一锁、recovery、ACL 与 hash 校验，以 session 最后替换为 commit marker；父进程
  仅用公开 terminate/kill 收尾，不访问 SDK 私有字段或 stop；
- challenge 明文仅写固定 ignored 私有文件供用户本机查看；公开 evidence 仅含固定状态、计数和 SHA-256，
  不得包含 App ID/Secret、tenant/open/chat/bot/message ID、正文、raw payload、URL 或路径；
- `profile-harden` 之后用户无需再手工填写 gate、mode 或 ID。7B-3 才允许 allowlist 导入 TASK-003 的
  `TEST_DATABASE_*` 并唯一解析 active tenant/user/有效 S1 scope；本轮不读取数据库，不改 models、migration、
  bootstrap、formal、Dify、评分、前端或生产 worker 语义。
- onboarding/profile writer 必须全程持有 OS no-share handle/独占锁；显式 recover 仅在能非阻塞取得同一
  lock 的独占所有权时回收 stale empty/partial lock，活跃 writer、access denied 或未知状态 fail closed。禁止
  Windows `os.kill(pid, 0)`、mtime 猜测和无条件 unlink；并发 recover 或新 writer 抢占后必须由
  `CREATE_NEW/O_EXCL` 再次 fail closed。recover 同时处理 profile update journal，且在读 profile 内容前先验
  最终私有 DACL；
- 完整有效窗口内的 `PREPARED/CAPTURING/CAPTURED` 及所有 `FINALIZED` 不得被 recover 覆盖；明确
  `CONFLICT/EXPIRED` 或可信 UTC 已过 `expires_at` 的 `PREPARED/CAPTURING` 允许 operator 显式清理并重新
  prepare。supervisor 到 challenge expiry 时原子提交一致的 `EXPIRED` session/evidence；自身 deadline 更早时
  只返回固定 timeout。即使 capture 未启动或已停止，`onboarding-status` 也用 store 的可信 UTC 在同一锁内
  原子过期 PREPARED/CAPTURING；不得回收 lock 或覆盖 CAPTURED/FINALIZED，不能把已过期 generation 永久
  显示为 READY/PARTIAL。

本轮验收必须包含 fake SDK/HTTP/子进程/clock/CSPRNG 的默认零网络测试，以及当前 Windows 上以 synthetic
`tmp_path` 完成的真实 ACL 集成测试；真实 discovery 未运行，不能以 Fake、子进程存活或本机 ACL 成功冒充
飞书连接/E2E。TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

### 第 7B-2 轮实施与验证记录

实现新增固定入口 `scripts/run_feishu_onboarding.py`、隔离 discovery runtime 与 stdlib `ctypes` Windows
DACL backend。`profile-harden` 先在不读内容的情况下收紧并复检固定 profile DACL，再允许 CAS updater
读取；`onboarding-status/recover` 同样不装载 env-file，只有 prepare/capture 由清洗 ambient environment 后的
精确 `.env.task011a.local` 装载。prepare 只调用 bot-info、生成两条 CSPRNG challenge 与提交 prepared generation；
capture 只注册 p2 `im.message.receive_v1`，严格规范化后复用既有状态机/store，并由父进程公开 terminate/kill
监督。该轮没有打开或修改真实 TASK-011A/TASK-003 profile，没有运行真实 bot-info、SDK、网络或数据库。

独立 Review 后的窄修进一步以 OS no-share handle/独占锁取代 PID 探活，并补齐 supervisor 对 capture commit
锁竞争的有界重试、challenge expiry 终态、stale/active lock 与 profile journal recovery、可重新 prepare 的
terminal/expired generation 语义；ACL 校验覆盖每条 allow ACE 的全部权限与 ACE flags。该窄修仍只使用
synthetic `tmp_path`/Fake/子进程，未读取真实 profile 或访问外部系统。

第二轮净审查补齐 profile updater 在“私有 temp 已创建、recovery journal 尚未创建”时崩溃的恢复语义：
固定写入顺序可证明正式 profile 尚未 replace，因此显式 recover 在取得 OS 独占锁并完成路径/ACL 校验后，
可不读取 temp 或 profile 内容而丢弃孤立 temp；journal 已存在的其他不一致仍 fail closed。回归同时证明活跃
writer 不可被 recover 抢占，孤立 temp 回收后可重新完成一次 CAS profile update。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync ruff check .` | 0 | 全仓通过；仅报告无法遍历既有 ignored Review 临时目录的非致命 warning |
| `uv --cache-dir <workspace-cache> run --no-sync mypy .` | 0 | 177 个源文件无类型问题 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <onboarding-runtime/state/contracts/artifact/baseline> -q -o cache_dir=<workspace-cache> --basetemp <workspace-temp>` | 0 | 最终 104 passed；覆盖默认禁用、仅 prepare/capture 装载精确 env-file、bot-info/CSPRNG、严格事件矩阵、同 sender/tenant 与明确 mention、重放/冲突/过期/re-prepare、无 supervisor 的 prepared/partial status 原子过期且不回收 active lock、capture commit LOCKED 有界重试、stale/active/empty/partial lock、无 journal 孤立 profile temp 的不读内容回收、profile update 前后 replace recovery、并发新 writer 抢占、子进程早退/超时/terminate/kill、单 SDK client 与仅 p2 注册 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest tests/api/test_feishu_onboarding_state.py -k windows -q -o cache_dir=<workspace-cache> --basetemp <workspace-temp>` | 0 | 当前 Windows 8 passed、43 deselected；真实 synthetic 目录/文件最终 DACL、每条 allow ACE/全部 flags、broad WRITE_DAC 与非 full-control 拒绝、CREATE_NEW 并发、active no-share lock 不可回收且当前进程继续运行、自然退出子进程 partial lock 可回收、未知权限 fail closed、写失败清理/handle 释放与 profile harden 不读内容均通过 |
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_feishu_contracts.py`，随后 artifact/onboarding/baseline tests | 0 | 确定性导出无漂移；合并入上述 104 项，其中独立 artifact/onboarding/baseline 24 passed |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider -q --basetemp <workspace-temp>` | 0 | 最终 779 passed、95 skipped；跳过项仍仅为未启用的 PostgreSQL profile 与未 provision 的批准评分来源 |

本轮未改变 OpenAPI、前端 contracts/runtime、PostgreSQL schema/migration 或生产 worker 语义，因此不运行
前端与真实 PostgreSQL 门禁。真实 profile harden、bot-info、challenge 展示、SDK capture 与后续 7B-3
S1/内部 UUID 解析仍须独立 Review 后执行；TASK 继续 `in_progress`。

## 第 7B-3A 轮权威授权链与租户内公开 S1 Principal 契约（2026-08-12）

开发实施阶段以干净提交 `1b70018` 为基线，只实现 PostgreSQL Schema、repository、领域契约和默认离线回归；
开发对话不读取、解析、哈希、复制或修改 TASK-011A/TASK-003 真实 profile，不运行真实数据库、飞书/Dify
网络、SDK、profile harden、discovery、provision 或外部状态变更。独立 Review 后续通过固定受控入口验证了
专用本机 PostgreSQL，仍未访问飞书/Dify。

冻结边界如下：

- 飞书 principal 每条消息都必须从 PostgreSQL 当前事实重新解析：tenant、user、permission scope 均 active，
  scope 当前有效且 classification 恰为 S1，并至少存在一条当前有效 active UserRole，关联 active Role 且
  tenant/user/scope 精确一致。实际 role code 排序去重后进入 formal principal；撤销/过期 grant、disabled
  role/tenant/user/scope 或 scope 过期均 fail closed，禁止硬编码 `feishu_employee`；
- 下一条线性 Alembic revision 基于 `0009`，为 app binding 增加 audience mode。既有行与默认值保持
  `mapped_only`；只有显式 `tenant_s1_public` 才同时绑定同 tenant 的 `public_user_id` 与
  `public_permission_scope_id`。组合 FK/check 保证 mapped-only 两字段均空、public 两字段均非空；运行时再
  通过同一权威授权 helper 证明该 user/scope 是有效 S1。升级不得自动扩大既有 app audience；
- provisioning profile 只增加一个默认 false 的 public-S1 开关。create-once/exact-idempotent/mismatch-
  fail-closed 把 audience 与 public user/scope 纳入 app binding；不会创建 User、UserRole、Role、scope，
  不扩大 runtime grants。disable app 即同时关闭 public fallback；
- principal resolution 先处理任何已存在的显式 identity。显式 row disabled、字段不一致或授权链无效时
  固定拒绝，绝不回退 public。只有完全不存在显式 row、app 精确启用 `tenant_s1_public`，且 SDK 已认证
  事件的 header/sender tenant 都等于 app tenant key、sender type 为 user，才可使用 app 的 public
  user/scope。该 resolution 只在飞书边界携带 `explicit_identity/tenant_s1_public` source，不修改通用
  `TrustedPrincipalRecord`；
- bot/app、跨租户事件在 principal query 前拒绝；群聊还须先通过 active internal chat allowlist 与明确
  mention 当前 bot。业务 TenantRow key 与飞书 tenant key 仍是不同命名空间，不做比较；
- accepted ingress 同事务持久化 `principal_source`，并在脱敏 audit 中保存同值；received/rejected/ignored
  必须 source 为空，数据库 constraint 阻止组合漂移。显式 identity disabled/撤权使用固定拒绝 decision，
  且不创建 Conversation/Command；
- direct conversation 仍由 app、p2p chat ID 与 principal user 稳定派生，因此共享 public principal 下不同
  员工的不同 p2p chat 不会共用 Conversation；内部群仍按 chat ID 共享。event/message 幂等语义不变；
- `tenant_s1_public` 只授权已批准的 S1 公开知识问答和 AG23 基础档位，不授权受限原文、S2+、Prompt/CoT、
  Provider raw、未批准评分、完整 KEI/KEP、最终总分或报告发布。当前可执行回滚为停 worker/outbound 并
  精确 disable app；audience 与全部事实/审计保留，不自动改绑或删除。

必测覆盖 migration metadata 与 upgrade/downgrade 离线结构、既有 row 默认 mapped-only、授权链全部失效
分支、实际排序 roles、显式负向覆盖、public same-tenant 成功/mapped-only 与无效 grant 拒绝、sender 预过滤
不调用 principal resolver、群 allowlist/@、共享 public principal 的 p2p 会话隔离、重放幂等、provision
replay/mismatch/rollback/disable，以及 runtime 42 项 grant 矩阵不变。真实 PostgreSQL 已由独立 Review 通过；
真实 onboarding/SDK/飞书 E2E 仍留待下一轮受控操作。本轮不更新 `MASTER_PLAN.md`，不把 TASK 标记 done。

第 7B-3A 轮离线实施证据：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_feishu_contracts.py`，随后 `pytest tests/contracts/test_feishu_contracts.py tests/contracts/test_feishu_artifacts.py` | 0 | Review 独立复跑 14 passed；确定性导出无漂移，callback/audit Schema 已同步，新 audit 仅增加受控 principal source 枚举 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest tests/database/test_feishu_public_migration.py` | 0 | Review P1 窄修后 2 passed；mock 证明 upgrade/downgrade 全部最终 check 名经 `op.f(...)`，并保留 mapped-only/backfill/无 grant 断言 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <7B-3A migration/authorization/principal/service/contracts 核心定向>` | 0 | Review P1 窄修后 41 passed |
| `uv --cache-dir <workspace-cache> run --no-sync pytest <全部 Feishu api/contracts/database 离线文件>` | 0 | 251 passed、23 skipped；skip 均为未启用 TASK-003 PostgreSQL profile 的显式集成测试 |
| `uv run --env-file <ignored TASK-003 profile> python scripts/verify_task011a_migrations.py roundtrip` | 0 | Review 受控复跑：target safe=true；initial `0009`、final `0010`，`roundtrip=true` |
| `uv run --env-file <ignored TASK-003 profile> python scripts/verify_task011a_migrations.py check` | 0 | Review 在 roundtrip 后复跑：initial/final 均为 `0010`，`alembic check=true` |
| `uv run --env-file <ignored TASK-003 profile> pytest tests/database/test_feishu_inbound.py tests/database/test_feishu_live_provisioning.py` | 0 | Review 真实 PostgreSQL 定向 22 passed |
| `uv --cache-dir <workspace-cache> run --no-sync ruff check .` | 0 | Review 独立全仓 Ruff 通过 |
| `uv --cache-dir <workspace-cache> run --no-sync mypy .` | 0 | Review 独立复跑 183 source files 通过 |
| `uv --cache-dir <workspace-cache> run --no-sync pytest -q -p no:cacheprovider --basetemp <workspace-temp>` | 0 | Review 独立默认离线全量 809 passed、99 skipped |
| `git diff --check`；29 个变更文件 UTF-8 与新增内容凭据/DSN/个人路径/private-key 模式扫描 | 0 | Review 独立 `git diff --check` 通过；whitespace 与 UTF-8 正常，四类新增敏感模式均为 0 |

独立 Review 的首次受控 PostgreSQL 复跑从 `0009` 开始，`0010` upgrade 因 check constraint 最终名称未用
`op.f(...)` 标记而触发 `UndefinedObject`（SQLSTATE `42704`）；该测试库随后已恢复到 `0009`。当前窄修已让
`0010` 所有最终 check 名在 upgrade/downgrade 中通过 `op.f(...)` 传递，并强化离线 migration mock 防止命名
convention 再次双重扩展。修复后 Review 已完成上述真实 roundtrip、check 与 22 项 PostgreSQL 定向验证，
专用测试库最终保持在 `0010`。

开发对话未读取或加载真实 profile；独立 Review 只把已忽略 TASK-003 profile 交给固定受控入口，未读取、输出
或记录其中任何值。该复跑未访问飞书/Dify 网络、未启动 worker，也未完成真实飞书消息 E2E。未改变 Web/
OpenAPI/前端 contract，因此不运行前端 lint/test/build。任务继续 `in_progress`。

## 第 7B-3B 轮 Onboarding Finalize 安全导入与唯一 S1 身份解析契约（2026-08-12）

本轮以干净提交 `0ff5daa` 为基线，只实现 `onboarding-finalize` 的仓库内离线切片。开发实施与测试只使用
synthetic `tmp_path`、Fake repository/clock/process；不得读取、输出、复制、哈希或修改真实 TASK-011A/
TASK-003 profile，不连接 PostgreSQL、飞书或 Dify，不运行 SDK、provision、preflight、worker 或 outbound。

冻结边界如下：

- 固定 CLI 只新增 `onboarding-finalize`；该命令与生产 ingress/worker 隔离，要求 live verify 与 onboarding
  gate 已开启、worker/outbound 均为 false，并只接受上一阶段 `discovery-capture` 或同一代已完成后的
  `provision` mode。成功只把 profile 准备到既有 `provision` 的输入状态，不自动连接数据库以外的服务、
  provision mapping、启动 worker 或发送消息；
- finalize 只信任经私有 store 完整校验的同一 `CAPTURED` generation：expected app/bot、两条 capture 的
  header/sender tenant、同一 user sender 与 group chat 必须继续精确一致；过期、冲突、缺字段、非 captured/
  finalized 或 generation 漂移均固定 fail closed；
- TASK-003 profile 不接受调用者路径。生产 resolver 只从当前 worktree 的 resolved Git common dir 推导原始
  checkout 根，并只接受该根精确 `.env.task003.local`；必须是 Git ignored、普通非 reparse、单 hardlink、
  有界 UTF-8 文件。测试只能通过显式 seam 指向 synthetic 根，不搜索其它 profile；
- 专用无插值 reader 只物化
  `TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_URL/TEST_DATABASE_RUNTIME_ROLE`，分别映射为
  `DB_MIGRATION_URL/DB_URL/DB_RUNTIME_ROLE`。受控 key 缺失/重复、BOM/非 UTF-8、非法 dotenv、续行/
  多行、插值、超限或不安全路径一律拒绝；其它合法行只逐行跳过，不能进入返回值、异常、repr、日志、
  evidence 或子进程环境。整个 TASK-003 profile 不得交给 `uv --env-file` 或裸 Alembic；
- 外层读取 TASK-003 前必须先运行不访问 `DB_*` 的固定内层 gate probe；只有已加固 TASK-011A profile 的
  live verify/onboarding/mode/App ID/worker/outbound 门禁，且私有 store 证明未过期的完整 CAPTURED，才返回
  固定 import-ready 并允许读取三项 allowlist。普通 CAPTURED 到达 `expires_at` 后必须在 TASK-003 loader 前
  固定拒绝，不能仅凭 profile mode 已为 `provision` 放行；
- profile-first 崩溃重放是唯一过期 CAPTURED 豁免：probe 必须在同一 store 锁内证明精确 recovery marker、
  temp/official evidence、CAPTURED/FINALIZED session、counts/candidate/profile hash 全部属于同一 generation，
  并原子读取已加固 TASK-011A profile，确认完整 profile hash 与 journal 一致且 mode 精确为 `provision`。
  缺失、篡改、部分匹配或 profile 漂移继续保持零 TASK-003 读取；已 FINALIZED generation 只有在同一 profile
  hash/mode 精确匹配时返回 replay-ready，外层直接报告 `FEISHU_ONBOARDING_FINALIZE_REPLAYED`，不读取
  TASK-003、不启动数据库内层；
- 两个 DSN 与 runtime role 复用 TASK-011A 专用测试库门禁：`postgresql+psycopg`、固定
  `127.0.0.1/imaging_business_test`、零项或唯一当前运行时支持的 `sslmode`、无 fragment、合法 role；outer environment
  继续清除应用/飞书/数据库/PG/TEST_DATABASE/UV/Python注入，只显式注入上述三项映射值；
- 数据库候选在只读事务中按 distinct `(tenant_id,user_id,permission_scope_id)` 唯一解析。候选必须由
  7B-3A 同一权威 evaluator 证明 tenant/user/scope active、scope 当前有效且 classification 精确 S1，并有
  当前有效 active UserRole 关联 active Role；多个 role code 属于同一 tuple，不构成歧义。零候选固定
  missing，多 tuple 固定 ambiguous；不得写库、创建或复制 S1/S2 scope、猜 UUID，亦不得比较业务 tenant key
  与飞书 tenant key。候选 query 前还必须在同一事务核对实际 `current_database()` 为
  `imaging_business_test`、`host(inet_server_addr())` 精确为无掩码 `127.0.0.1`、`current_user` 精确匹配导入
  role；错误库、其它地址、`/32`、空值、role 漂移或 SQL 异常均固定拒绝且不得进入候选 query；
- profile updater 只扩展既有 allowlist，以 ACL、O_EXCL OS lock、CAS、journal、same-volume temp、fsync 和
  atomic replace 一次写入捕获的四个外部 ID、解析的三个内部 UUID、三项 DB 配置，并固定设置
  `FEISHU_TENANT_S1_PUBLIC_ENABLED=true`、`FEISHU_ONBOARDING_ENABLED=true`、
  `FEISHU_LIVE_MODE=provision`、`FEISHU_PROVISION_FETCH_BOT_INFO=false`。App ID 必须匹配 captured app；
  worker/outbound 必须保持 false、live verify gate 必须为 true；App ID/Secret、注释及非托管行逐字节保留；
- 跨文件提交持有 onboarding generation 独占锁，以 profile CAS/独占锁先完成 profile replace并取得新 hash，
  再调用既有 `finalize_onboarding_session` 以 session-last 方式提交同一代 FINALIZED evidence/session。若 profile
  已精确等于期望而 session 仍 CAPTURED，精确 replay 可补交 FINALIZED；FINALIZED 与同一 profile 返回
  `FEISHU_ONBOARDING_FINALIZE_REPLAYED`。只有同代 FINALIZED temp/evidence、profile 精确 hash 与旧
  CAPTURED/FINALIZED commit marker 能共同证明的中断 finalize journal 才可续交；部分匹配、不同
  generation/hash/value、active lock 或其它 recovery 状态均拒绝并要求显式 recover，不能覆盖或合并两代。
  resume 必须沿用同一 recovery marker，连续完成 evidence→session，并在 official session/evidence 的
  counts/session/candidate/profile hash 全量复检一致后才移除 marker，禁止先 cleanup 再重建 journal；
- 公开 evidence 仍只有固定 mode/outcome/status/count/hash；不得出现 ID、UUID、路径、DSN、role、Secret、
  URL 或 profile 值。status 能显示 FINALIZED；该轮 recover 不覆盖 CAPTURED/FINALIZED，也不以 PID/mtime
  抢锁；后续 7B-7 仅为“已过期 CAPTURED + discovery-capture profile proof”增加显式窄例外。

必测覆盖固定 CLI/gate/mode/environment scrub、过期 CAPTURED 在 TASK-003 loader 前拒绝、合法 profile-first
崩溃重放与 FINALIZED 零数据库导入 replay、TASK-003 exact path 与 allowlist 正反例、唯一/零/多 tuple 和
完整授权失效矩阵、captured/profile 一致性、bytewise preservation，以及 profile/session 两阶段提交各崩溃点、
精确 replay、mismatch、active lock 与并发 finalize。无 migration、OpenAPI、Dify、formal、评分、Web 或
生产 worker 变化；真实 PostgreSQL/onboarding/SDK/飞书 E2E 仍留给独立 Review 后的受控下一轮。本轮不更新
`MASTER_PLAN.md`，不把 TASK 标记 done。

### 第 7B-3B 轮实施与独立 Review 证据（2026-08-12）

- 全部命令均使用 workspace 内专用 `UV_CACHE_DIR` 和 `--basetemp`；未加载或读取任何真实 profile，未访问
  PostgreSQL、飞书或 Dify，未启动 SDK/worker，未执行 provision、migration 或外部网络；
- `uv run --no-sync ruff check .`：exit 0，全部通过；
- `uv run --no-sync mypy .`：exit 0，188 source files 通过；历史不可读 ignored tmp 目录仅产生 discovery
  warning，不影响已配置的源码范围；
- 7B-3B onboarding/state/runtime/repository/authorization/migration-verifier 定向：exit 0，201 passed、
  4 skipped；其中 3 项为未启用真实 TASK-003 PostgreSQL profile，1 项为当前 Windows 无符号链接创建权限，
  hardlink 与路径门禁仍由独立 synthetic 用例通过；
- 全部 Feishu API/contracts/database 默认离线矩阵：exit 0，275 passed、24 skipped、601 deselected；skip
  均为未启用真实 PostgreSQL profile或当前 Windows 无符号链接权限；
- `scripts/export_feishu_contracts.py`：exit 0；导出后 Feishu contract/onboarding drift：29 passed，artifact
  无变更；
- 默认全量 `pytest -p no:cacheprovider`：exit 0，861 passed、100 skipped；
- 独立 Review 提出的过期 import-probe P2 已补 7 项回归：普通/伪 `provision` 的过期 CAPTURED 在 TASK-003
  loader 前拒绝；缺失/篡改 journal 与 profile hash 漂移拒绝；精确 profile-first 崩溃重放可继续；FINALIZED
  精确 replay 只运行 probe 子进程且 TASK-003 loader 调用数为 0；
- `git diff --check`：exit 0。变更文件 UTF-8/BOM 与敏感模式扫描在本轮最终自查执行；本轮不涉及
  OpenAPI/前端 contract 或 Web 代码，因此未运行前端门禁；
- 独立 Review 在最终窄修后复跑 7B-3B 核心定向：174 passed、1 skipped；全仓 Ruff、188 source files
  mypy 均通过；默认离线全量再次得到 861 passed、100 skipped。16 个变更文件严格 UTF-8/BOM、个人路径、
  private-key 与凭据赋值扫描未发现真实敏感信息，`git diff --check` 通过；P0/P1/P2/P3 无遗留；
- 当前仅形成离线实现证据，不表示唯一 S1 候选已在真实库解析成功，不表示本地 onboarding 已 finalize，
  也不表示真实 provision、preflight、连接、单聊/群聊挑战或飞书 E2E 已完成。TASK 保持 `in_progress`。

## 第 7B-4 轮 Discovery 脱敏拒绝原因契约（2026-08-12）

受控真实 discovery 已完成 profile harden、bot-info、长连接建立及机器人加入内部测试群，但两次新 challenge
均在第一条匹配消息进入 `FEISHU_DISCOVERY_CONFLICT`；公开 evidence 仅能证明 `conflicts=1`、direct/group/
replays 均为 0，尚不能证明具体结构门禁失败原因。该事实不等于 discovery 接通，也不得据此放宽任何校验。
本轮开发只使用 synthetic/Fake 离线数据，不读取或搜索真实 profile/private session/challenge/外部 ID/消息，
不连接飞书、Dify 或 PostgreSQL，不操作现有外部状态。

冻结边界如下：

- 新增固定 allowlist `FeishuOnboardingRejectionReason`，至少区分 sender type、header/sender tenant、header/message
  时间早于 issued 或晚于 callback now、mention tenant、app、direct/group chat 结构、direct unexpected mentions、
  group bot mention set、跨消息 tenant/sender/fingerprint、同 kind 不同 observation、challenge mismatch 与
  unknown/normalization；枚举值不得携带 ID、hash、路径、正文、时间值、SDK raw 或异常文本；
- SDK callback 只负责严格规范化、识别匹配 challenge 与构造脱敏领域 candidate；结构原因必须由领域状态机按
  固定顺序决定。普通不匹配文本继续 ACK/ignore 且不写 evidence；无法安全规范化或未知异常固定 fail closed 为
  `unknown_or_normalization`，不得记录异常正文或 raw payload；
- 公开 onboarding evidence 新增 optional nullable `rejection_reason`。新产生的 conflict 必须写固定 reason；
  prepared/partial/captured/finalized/replay/expired 保持 null。字段可选以兼容既有无 reason 的 v1 evidence，
  但任何非 conflict 状态携带 reason 必须拒绝；CLI 输出继续只含既有固定 `FEISHU_*` 状态码；
- 无参数 `reject_challenge` 与粗粒度 `_conflict` 路径迁移为显式 reason；同 kind 精确 observation 仍为 replay，
  不同 observation 固定 `existing_kind_different_observation`。第二条 challenge 与第一条的 tenant、sender 或
  event/message fingerprint 冲突分别确定性记录对应 reason；并发提交、持久化重读与 recovery 不得漂移 reason；
- 本轮只增加诊断可观测性，不改变 challenge、TTL、same sender/tenant、明确 @、chat type、幂等、ACL、锁、
  session-last、provision 或生产 ingress/worker 语义。下一轮受控 live capture 只能用固定 reason 定位，不能把
  reason 当作“为了通过”而接受未知事件的依据。

必测覆盖每个 reason、普通消息 ignore、精确 replay/同 kind 冲突、并发与持久化恢复、旧 v1 evidence 兼容、
公开 evidence/CLI 无敏感值，以及 Schema 确定性导出与漂移。TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

### 第 7B-4 轮实施与独立 Review 证据（2026-08-12）

- 领域状态机已冻结 20 个固定 rejection reason；SDK callback 只提交规范化 candidate，普通不匹配消息保持
  ignore，无法安全规范化的事件固定记录 `unknown_or_normalization`。公开 evidence 只新增 optional nullable
  `rejection_reason`，CLI 固定状态码与既有 v1 evidence 兼容边界未改变；
- `uv run --no-sync python scripts/export_feishu_contracts.py`：exit 0；随后 Feishu contract/schema/drift
  定向 `53 passed`；
- onboarding domain/artifact/state/runtime 定向：exit 0，`129 passed`；覆盖全部 reason、非 conflict reason
  必须为空、旧 evidence 兼容、普通消息 ignore、并发晚到 callback、session-last 提交失败与 recovery 后不漂移；
- `uv run --no-sync ruff check .`：exit 0；`uv run --no-sync mypy .`：exit 0，`188 source files`；
- Feishu API/contracts/database 默认离线范围：exit 0，`301 passed, 24 skipped, 601 deselected`；默认离线
  全量：exit 0，`887 passed, 100 skipped`。skip 均保持既有无受控 PostgreSQL profile/当前平台能力边界；
- 独立 Review 复跑 onboarding contract/artifact/state/runtime 定向 `129 passed`，全仓 Ruff 与 188 source files
  mypy 均通过，默认离线全量再次得到 `887 passed, 100 skipped`；10 个变更文件严格 UTF-8/BOM、个人路径、
  private-key 与凭据模式扫描未发现真实敏感信息，`git diff --check` 通过；P0/P1/P2/P3 无遗留；
- 本轮未读取或搜索真实 profile/private session/challenge，未连接 PostgreSQL、飞书或 Dify，未启动 SDK、
  worker 或出站投递，也未操作外部状态。未改变 OpenAPI、前端 contract 或 Web 代码，因此未运行前端门禁；
- 当前证据只证明下一次受控 live capture 可用固定 reason 诊断，不证明 discovery 已接通，也不证明两次真实
  conflict 的具体原因。真实复采与飞书 E2E 仍留待独立受控轮次，TASK 保持 `in_progress`。

## 第 7B-5 轮事件时间有界容差契约（2026-08-12）

7B-4 脱敏 reason 上线后的受控真实诊断 capture 已把首个失败定位为
`header_timestamp_after_callback_now`；同轮公开飞书 HTTPS Date 探针观测到 `server_minus_local_seconds` 约
为正 1.2 秒。该数值只记录本次受控证据，不视为飞书平台永久保证。用户页面已核对 direct/group 各一次，群消息
为蓝色真实 @ 且格式正确；这些事实不替代领域安全门禁，也不表示 discovery 已完成。

本轮只冻结并实现以下窄修：

- 领域常量 `DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE` 固定为 5 秒，不读取 payload、profile、环境变量，也不提供
  operator 调参入口；
- header/message `created_at` 接受闭区间 `[issued_at - tolerance, callback now + tolerance]`。低于下界继续
  分别记录 `header/message_timestamp_before_issued`，高于上界继续分别记录
  `header/message_timestamp_after_callback_now`；上下边界及内外 1 微秒必须确定性测试；
- 本地 session `now` 继续严格要求位于 `[issued_at, expires_at]`，不得借事件容差延长 challenge TTL、finalize、
  provision 或 recovery 窗口；
- challenge 使用 CSPRNG 且 issued 前不可知，5 秒容差仅处理可信飞书服务端时钟与传输抖动。same app、header/
  sender tenant、same sender、direct/group chat、群内明确 @、message/event fingerprint、幂等与其它 reason 顺序
  均保持不变；不得为真实通过继续放宽容差或其它校验；
- 本轮仍只使用 synthetic/Fake 离线测试，不读取或搜索真实 profile/private session/challenge/外部 ID/消息，
  不联网、不连接 PostgreSQL、不操作任何外部状态。TASK 保持 `in_progress`。

### 第 7B-5 轮实施与独立 Review 证据（2026-08-12）

- 领域常量已固定为 5 秒，header/message 下界、上界及内外 1 微秒共 12 组边界回归通过；另有 4 组回归
  证明 session callback `now` 在 issued/expires 边界包含、越界 1 微秒即失败，事件容差不延长 TTL；
- onboarding contract/state/runtime 定向：exit 0，`143 passed`；其中 synthetic SDK callback 的服务端时间领先
  1.2 秒可进入 `DISCOVERY_PARTIAL` 且 reason 为空，超过固定容差仍保留既有精确 reason；
- `uv run --no-sync python scripts/export_feishu_contracts.py`：exit 0，导出无漂移；随后 Feishu contract/schema/
  artifact 定向：exit 0，`69 passed`；
- `uv run --no-sync ruff check .`：exit 0；历史 ignored 且 ACL 不可读的临时目录仅产生既有 discovery warning，
  无 lint finding。`uv run --no-sync mypy .`：exit 0，`188 source files`；
- Feishu API/contracts/database 默认离线范围：exit 0，`318 passed, 24 skipped, 601 deselected`；默认离线
  全量：exit 0，`904 passed, 100 skipped`。skip 均为既有无受控 PostgreSQL profile/平台能力边界；
- 本轮未改 Schema、OpenAPI、前端 contract 或 Web 代码，因此未运行前端门禁；未读取或搜索任何真实 profile、
  private generation、challenge、外部 ID 或消息，未联网、未连接数据库、未运行真实 SDK 或操作外部状态；
- 本轮只修复已定位的有界时钟偏差误判，不证明 discovery 已完成。下一次真实受控 capture、finalize、provision
  与飞书 E2E 仍为后续门禁，TASK 保持 `in_progress`。
- 独立 Review 在同一完整 6 文件 diff 上复跑 onboarding contract/state/runtime：exit 0，`143 passed`；
  `ruff check --no-cache .`：exit 0；`mypy .`：exit 0，`188 source files`；默认离线全量：exit 0，
  `904 passed, 100 skipped`。独立新增行与文件编码扫描结果为 6 文件、无 BOM、无 UTF-8 错误、无凭据值、
  私钥标记或个人绝对路径；`git diff --check` 通过。独立完整 diff 审查确认 5 秒只作用于 event/header 时间窗口，
  session TTL/finalize/provision、权限、同发送者、chat、明确 @、fingerprint、幂等和 fail-closed reason 均未放宽；
  P0/P1/P2/P3 findings 均为空。

## 第 7B-6 轮 Git common-dir UTF-8 解码修复（2026-08-12）

受控真实 discovery 已达到 `CAPTURED`，公开计数为 direct/group 各 1、replay/conflict 均为 0；这只证明两条
challenge 已安全捕获，不表示 finalize、数据库导入、provision 或飞书 E2E 已完成。随后 finalize 在读取任何
TASK-003 profile 前固定失败。独立 Review 仅用路径元数据证明：Windows 当前代码页下的
`subprocess.run(..., text=True)` 将 Git 返回的 UTF-8 中文 common-dir 路径误解码，Python 结果与 PowerShell
路径长度不同且解码结果不存在，因而 resolver 正确地 fail closed 为 `FEISHU_TASK003_PROFILE_INVALID`。

本轮冻结以下最小修复：

- `_resolved_git_common_dir` 必须以 bytes 捕获 Git stdout，不依赖 locale，再以 UTF-8 strict 解码；只允许单一
  非空路径与 Git 正常的唯一末尾 LF，不做 `strip()` 或宽松 fallback；
- BOM、NUL、CR、内嵌/多余 LF、多行、非 UTF-8、任何 stderr、nonzero 或非 bytes 输出全部固定失败，不把
  stdout/stderr、路径或异常正文写入 CLI/evidence；
- 解码后继续由既有 resolver 要求 `common.name == ".git"` 且目录真实存在，再检查固定 TASK-003 profile 的
  regular/reparse/hardlink/size/ignore 边界；不搜索其它 profile，不改变 allowlist reader、finalize、DB 或
  onboarding 状态；
- 离线测试必须同时覆盖 ASCII 与中文 absolute common-dir 成功，以及上述全部非法输出和 `.git` 名称/存在性
  失败。开发实施期间不读取或搜索真实 profile/private generation/challenge/ID/消息/DSN/凭据，不联网、不连接
  PostgreSQL、不执行真实 finalize 或操作外部状态；TASK 保持 `in_progress`。

### 第 7B-6 轮实施与独立 Review 证据（2026-08-12）

- `_resolved_git_common_dir` 已改为 `text=False` bytes 捕获和 UTF-8 strict 解码；ASCII/中文路径成功回归，BOM、
  NUL、CR、空值、非 UTF-8、内嵌/多余 LF、stderr、nonzero、非 bytes 输出以及错误/不存在 `.git` 均固定拒绝；
- `uv run --no-sync pytest -p no:cacheprovider tests/api/test_feishu_onboarding_finalize.py`：exit 0，
  `41 passed, 1 skipped`；skip 为当前 Windows 无符号链接创建权限，既有 hardlink/reparse 与本轮路径测试通过；
- `uv run --no-sync ruff check .`：exit 0，无 finding；历史 ignored 且 ACL 不可读临时目录只产生既有 discovery
  warning。`uv run --no-sync mypy .`：exit 0，`188 source files`；
- 默认离线全量 `pytest -p no:cacheprovider`：exit 0，`909 passed, 100 skipped`；skip 均为既有无受控
  PostgreSQL profile、当前平台能力或批准评分源未 provision；
- `git diff --check`：exit 0；4 个变更文件 UTF-8/BOM、凭据赋值、DSN、URL、个人绝对路径、private-key、
  UUID 与真实样式飞书 ID 新增行扫描均为 0；
- 本轮未改变 Schema、OpenAPI、前端、数据库、SDK、production worker 或外部配置，因此未运行 contract export、
  前端或真实 PostgreSQL/飞书门禁；未读取或搜索任何真实 profile/private state/challenge/ID/消息/DSN/凭据，
  未执行真实 finalize、网络或外部操作。真实 finalize/provision/E2E 仍待独立受控轮次，TASK 保持 `in_progress`。
- 独立 Review 在完整 4 文件 diff 上复跑 finalize 定向：exit 0，`41 passed, 1 skipped`；Ruff 定向和全仓
  `mypy .` 均 exit 0，后者为 `188 source files`。另以真实 Git 命令但不读取 profile 验证 common-dir 解码结果：
  与 PowerShell 获得的路径相等、目录存在且名称精确为 `.git`。新增行扫描为 4 文件、无 BOM、凭据赋值、私钥
  或个人绝对路径；`git diff --check` 通过。完整 diff 审查确认修复只改变 Git stdout 的严格解码边界，不放宽
  profile、allowlist、数据库、CAPTURED 时限或 finalize 门禁；P0/P1/P2/P3 findings 均为空。

## 第 7B-7 轮过期 CAPTURED 显式 re-arm 契约（2026-08-12）

7B-6 修复后，真实 finalize 已不再被 Git common-dir 解码阻断，但既有 `CAPTURED` generation 的短期窗口已在
开发与 Review 期间到期；finalize import probe 因此固定拒绝，而既有 `recover` 对全部 `CAPTURED` 返回
no-recovery，造成 operator 既不能 finalize，也不能安全生成新一代。禁止人工删除 ignored 私有状态。本轮只修复
这一离线恢复 liveness 缺口，不读取、搜索、输出或修改真实 profile/private session/challenge/ID/消息/DSN/凭据，
不执行真实 recover/prepare/capture/finalize、数据库、网络或外部操作。

冻结以下 fail-closed 契约：

- 只有 operator 显式调用既有 `recover`，且私有 session/challenge/evidence 构成完整一致的已提交
  `CAPTURED` generation、store 的可信 UTC 已达到 `expires_at`、固定 profile 在 profile 独占锁内精确证明
  `FEISHU_LIVE_MODE=discovery-capture` 时，才可丢弃该代并恢复到可重新 prepare；调用者不能传入布尔值绕过
  profile proof；
- 未过期 `CAPTURED`、所有 `FINALIZED`、`provision`/未知/缺失 mode、profile snapshot/ACL/lock 失败、
  generation 内容或 hash 不一致均不得清理。既有 `PREPARED/CAPTURING` 过期及 `CONFLICT/EXPIRED` 恢复语义
  保持不变；
- profile updater recovery 必须先执行；任何有效 onboarding finalize recovery marker/temp 继续拥有最高优先级，
  不得按过期 capture 清除。profile-first 崩溃若恢复后 profile 已为 `provision`，必须保留 `CAPTURED` 供精确
  finalize recovery/replay；
- 过期 capture 回收必须按 onboarding lock → profile lock 的既有顺序取得 OS 独占锁，并持有 profile lock 直至
  generation 清理结束，防止 mode proof 与回收之间的 TOCTOU；active lock、profile recovery/temp 或 snapshot
  失败固定拒绝且不得改动 generation；
- 成功回收只表示可以重新执行 `discovery-prepare` 并现场发送两条新 challenge，不表示本轮已重发、finalize、
  provision、连接数据库或完成飞书 E2E。TASK 继续为 `in_progress`。

### 第 7B-7 轮离线实施与独立 Review 证据（2026-08-12）

- `OnboardingPrivateStore.recover` 仅对完整、hash 一致且已过期的 `CAPTURED` 请求 profile proof；
  `AtomicProfileUpdater` 在固定 profile lock 内拒绝 temp/recovery，并只在 mode 精确为 `discovery-capture` 时执行
  同锁保护下的 generation discard。`recover_onboarding` 先处理既有 profile journal，再协调上述 proof；
- synthetic 回归覆盖过期 capture + discovery mode 回收并重新 prepare、未过期边界、`provision`/未知/缺失
  mode、profile snapshot 失败、active profile lock、漂移 evidence、`FINALIZED`、profile-first recovery 和有效
  finalize journal；没有测试读取真实 ignored 状态或建立数据库/网络连接；
- onboarding state/runtime/finalize 定向：exit 0，`138 passed, 1 skipped`；skip 为当前 Windows 无符号链接创建
  权限，既有 hardlink/reparse 与本轮 recovery 锁/一致性回归均通过；
- `uv --cache-dir <workspace-cache> run --no-sync ruff check .`：exit 0；
  `uv --cache-dir <workspace-cache> run --no-sync mypy .`：exit 0，`188 source files`；默认离线全量
  `pytest -p no:cacheprovider` 使用独立 workspace basetemp：exit 0，`917 passed, 100 skipped`；
- `git diff --check`：exit 0；6 个 tracked 变更文件 UTF-8 strict/BOM 与新增行凭据赋值、DSN、真实样式飞书
  ID、个人绝对路径、private-key 扫描均为 0。本轮未改变 schema/contract、数据库、SDK、production worker、
  Dify、OpenAPI 或前端，因此未运行 contract export、真实 PostgreSQL/飞书或前端门禁；
- 真实 re-arm、challenge 重发、finalize/provision 与飞书 E2E 仍待独立 Review 后的受控操作。
- 独立 Review 审查完整 6 文件 diff，并复跑 expired-CAPTURED/profile-first/finalized 关键路径：exit 0，
  `8 passed, 80 deselected`；全仓 Ruff 和 `mypy .` 均 exit 0，后者为 `188 source files`。新增行扫描确认
  6 文件无 BOM、凭据赋值、私钥或个人绝对路径，`git diff --check` 通过。审查确认完整 generation 校验先于
  discard，onboarding lock → profile lock 顺序与 finalize 一致，profile lock 持有至清理完成；finalize journal、
  profile-first `provision`、未过期 CAPTURED、FINALIZED、漂移/锁/ACL/快照失败均 fail closed。P0/P1/P2/P3
  findings 均为空。

## 第 7B-8 轮 Windows Selector event-loop 入口修复（2026-08-12）

受控真实新代已达到 `CAPTURED`，公开计数为 direct/group 各 1、replay/conflict 均为 0；finalize import probe
固定返回 ready，但 target resolver 固定失败。独立脱敏诊断已排除认证、库不存在、拒绝、超时和 SSL 类别，并将
第一次只读事务异常归类为 `event_loop`：Python 3.12 Windows 默认 Proactor event loop 与 psycopg async 不兼容。
这不表示目标解析、finalize、数据库写入或飞书 E2E 已成功。

本轮冻结以下极小入口契约：

- 仅 `scripts/run_feishu_onboarding.py` 的 `--inner` async 路径在 Windows 上、且公开 policy 可用时，于任何
  coroutine 创建和 `asyncio.run` 前显式安装 `asyncio.WindowsSelectorEventLoopPolicy()`；模块 import、outer
  launcher、capture child 与库代码不得产生 event-loop policy 全局副作用；
- 该脚本所有 inner command 共用同一入口封装。非 Windows 不构造或安装 Windows policy；Windows policy
  缺失、构造或设置失败时固定返回 `FEISHU_ONBOARDING_OPERATION_FAILED`，不进入 async mode，不输出异常正文；
- 修复只改变 Windows event-loop runtime 兼容层，不放宽 TASK-003 allowlist、DSN/目标库、只读事务、授权、
  CAPTURED/finalize、profile 或外部 ID 门禁。本轮不读取或操作真实 profile/private state，不执行真实
  finalize、数据库、网络或外部操作，TASK 保持 `in_progress`。

### 第 7B-8 轮离线实施与独立 Review 证据（2026-08-12）

- synthetic launcher 回归证明 Windows 顺序为 policy factory → policy setter → async runner；非 Windows 只进入
  runner；policy 缺失/设置失败均不启动 coroutine，CLI stdout 仅固定失败码；
- `uv --cache-dir <workspace-cache> run --no-sync pytest -p no:cacheprovider tests/scripts/test_run_feishu_onboarding.py -q`：
  exit 0，`5 passed`；
- `uv --cache-dir <workspace-cache> run --no-sync ruff check .`：exit 0；
  `uv --cache-dir <workspace-cache> run --no-sync mypy .`：exit 0，`189 source files`；默认离线全量
  `pytest -p no:cacheprovider` 使用独立 workspace basetemp：exit 0，`922 passed, 100 skipped`；
- `git diff --check`：exit 0；4 个变更文件 UTF-8 strict/BOM、尾随空白与新增行凭据赋值、DSN、真实样式飞书
  ID、个人绝对路径、private-key 扫描均为 0；
- 本轮未改变 domain/schema/contract、数据库、SDK、production worker、Dify、OpenAPI 或前端；未读取或搜索真实
  profile/private state/ID/消息/DSN/凭据，未执行真实 finalize、数据库、网络或外部操作。真实 finalize/target
  resolution/provision/worker/E2E 仍待独立 Review 后的受控重试。
- 独立 Review 审查完整 4 文件变更并复跑入口回归：exit 0，`5 passed`；定向 Ruff 与全仓 `mypy .` 均
  exit 0，后者为 `189 source files`。审查确认 policy 安装发生在 coroutine 创建之前，非 Windows、outer、
  capture child 与 import 均无副作用，Windows policy 缺失/构造/设置异常统一固定失败且不进入 async 逻辑；
  P0/P1/P2/P3 findings 均为空。

## 第 8A 轮 Finalize 数据库 SSL mode 同步与受控 Reconcile 契约（2026-08-12）

真实 onboarding 已达到 `FINALIZED`；随后既有 `provision` 固定返回
`FEISHU_LIVE_CONFIGURATION_INVALID`。受控字段级探针只比较模式、不输出配置值，证明 TASK-003 migration/
runtime URL 的有效 `sslmode` 相同，但 FINALIZED profile 中模板遗留的 `DB_SSL_MODE` 与其不一致。根因是
7B-3B finalize 只导入三项 DB 字段，没有把 URL 的有效 SSL mode 纳入同一 profile generation。本轮开发只用
synthetic `tmp_path`/Fake，不读取或搜索真实 profile/private state/DSN/凭据，不连接 PostgreSQL、飞书或 Dify，
不运行真实 reconcile/provision/worker，也不操作外部状态。

冻结以下最小修复：

- TASK-003 migration/runtime URL 必须先通过既有 `validate_task011a_database_target`，再分别确定有效 SSL mode：
  URL 显式唯一且运行时支持的 `sslmode` 时取该值，当前集合固定为
  `disable/prefer/require/verify-ca/verify-full`；`allow` 在导入前 fail closed。未显式提供时固定为 `require`；
  两者不一致固定 fail closed。该 mode
  由 repr-redacted `Task003AllowedEnvironment` 携带并以 `DB_SSL_MODE` 显式传给 finalize/reconcile 内层；
- `DB_SSL_MODE` 纳入 profile updater 的受控可更新字段、finalize snapshot/expected/update。未来 finalize 必须以
  同一 CAS 原子同步 DB migration/runtime URL、runtime role 与 SSL mode；App ID/Secret、注释和非托管行逐字节
  保留，worker/outbound 继续为 false；
- 新增固定无参数、默认不运行的 `onboarding-reconcile-db-ssl`。outer 先通过精确 ignored profile 启动零 DB
  import probe，证明 generation 为 `FINALIZED`、App/gate/mode/worker/outbound 合法，且 profile 要么与 session
  的 finalized hash 完全一致，要么只发生一个可证明的标准 `DB_SSL_MODE` 字段变化；之后才 allowlist 读取固定
  TASK-003 profile。正式内层再次证明三项 DB 字段与 allowlist 精确一致，并以 CAS 只更新 `DB_SSL_MODE`；
- reconcile 使用既有 `onboarding lock -> profile lock` 顺序：profile replace 成功后，以 evidence-first、session-last
  的同一 recovery marker 把新 profile hash 绑定回原 FINALIZED generation。若在 profile replace 后、session
  提交前崩溃，重放必须以旧 finalized hash 的单字段前身证明、当前精确 profile 和同代 recovery 续交；完整
  replay 固定返回 `FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED`。任何其它字节、DB 字段、generation、hash、
  recovery、lock 或 mode 漂移固定失败，不覆盖、不拼接两代；
- CLI 只输出 `FEISHU_ONBOARDING_DB_SSL_RECONCILED`、`FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED` 或固定
 失败码，不输出 mode 值、DSN、role、路径、ID、hash 或异常正文。成功只为随后独立 `provision` 修正本机输入，
  不自动执行 provision/preflight/worker/network；
- 必测包含显式/默认 SSL mode、migration/runtime mixed mode、profile/secret bytewise preservation、DB 三字段与
  FINALIZED hash 漂移、worker/outbound/default-off、profile replace 与 session replace 各崩溃点、同代 recovery/
  exact replay、异常脱敏和 Windows launcher policy。TASK 保持 `in_progress`，不更新 `MASTER_PLAN.md`。

### 第 8A 轮实施与离线验证证据（2026-08-12）

- 新增有效 SSL mode 派生与一致性门禁；TASK-003 allowlist 现在只输出三项 DB 配置及派生后的
  `DB_SSL_MODE`，repr/异常仍脱敏。未来 finalize 将四项字段绑定到同一 FINALIZED profile generation；
- 独立 Review 发现 TASK-011A 目标门禁曾接受 `allow`，但通用 `DatabaseSettings` 与 Feishu worker runtime
  均拒绝该值，可能生成后续必然失败的 profile。本轮把五值支持集合提升为共享运行时事实源，target/finalize/
  worker 同源校验，并新增 `allow` 在 TASK-003 导入前固定失败的回归；
- 新增默认关闭的固定 `onboarding-reconcile-db-ssl`。它先做不导入 TASK-003 的 FINALIZED/profile hash probe，
  再只对固定 allowlist 三项 DB 字段完全一致、worker/outbound=false、mode=`provision` 的同一代执行
  `DB_SSL_MODE` 单字段 CAS，并以 evidence-first、session-last 续交新 profile hash；
- profile replace 前失败、replace 后进程中断、evidence/session replace 前后失败、journal recovery、同代 exact
  replay、profile/DB 字段漂移、worker/outbound/default-off、App Secret/注释/非托管行逐字节保留及 mixed SSL
  mode 均由 synthetic 回归覆盖；受时钟影响的 discovery supervisor 测试同步显式注入固定 UTC 时钟，避免测试
  日期推进造成假过期；
- `uv run --no-sync pytest tests/api/test_feishu_onboarding_finalize.py tests/api/test_feishu_onboarding_runtime.py
  tests/scripts/test_run_feishu_onboarding.py -q -p no:cacheprovider --basetemp <workspace-basetemp>`：exit 0，
  113 passed、1 skipped；skip 为当前 Windows 无符号链接创建权限；
- P1 支持集合收敛后，finalize/SDK runtime/migration verifier/onboarding 组合定向：exit 0，159 passed、1 skipped；
  `allow` 在 TASK-003 导入层和 Feishu worker 配置层均由固定异常 fail closed；
- `uv run --no-sync pytest tests/api tests/contracts tests/database tests/scripts -k feishu -q
  -p no:cacheprovider --basetemp <workspace-basetemp>`：exit 0，395 passed、24 skipped、620 deselected；skip 仅为
  未启用真实 TASK-003 PostgreSQL profile及当前 Windows 无符号链接权限；
- `uv --cache-dir <workspace-uv-cache> run --no-sync python scripts/export_feishu_contracts.py`：exit 0，导出后
  tracked artifact 无漂移；随后 Feishu artifact/contracts：exit 0，15 passed。首次未指定专用 cache 的导出命令
  因全局 uv cache ACL 拒绝而在脚本启动前 exit 2，随后按仓库约定改用工作树内 cache 通过；
- `uv --cache-dir <workspace-uv-cache> run --no-sync ruff check .`：exit 0；只报告历史 ignored 临时目录的
  ACL discovery warning，全部受管源码检查通过；`uv --cache-dir <workspace-uv-cache> run --no-sync mypy .`：
  exit 0，193 source files 通过；
- `uv --cache-dir <workspace-uv-cache> run --no-sync pytest -q -p no:cacheprovider
  --basetemp <workspace-basetemp>`：exit 0，981 passed、100 skipped；默认测试未加载真实 profile、未连接
  PostgreSQL/飞书/Dify，也未启动 SDK/worker 或执行 reconcile/provision；
- 16 个 tracked 变更文件 UTF-8 strict/BOM 检查为 0 invalid/0 BOM；个人绝对路径、private-key、非 synthetic
  DSN、飞书 ID 与凭据赋值扫描均为 0；`git diff --check` exit 0。无 OpenAPI/前端 contract 或 Web 代码变化，
  因此未运行前端门禁。独立 Review 已审查完整 16 文件 diff，并发现、修复及复审通过 `allow` 支持集合 P1；
  Review 复跑 onboarding finalize/runtime/script、SDK runtime 与 live verify 组合定向：exit 0，161 passed、
  1 skipped；定向 Ruff exit 0；定向 mypy exit 0，8 source files；默认全量 exit 0，981 passed、100 skipped；
  `git diff --check` exit 0，最终 P0/P1/P2/P3 均 clear。真实 reconcile/provision 与飞书 E2E 仍待后续受控轮次，TASK 保持
  `in_progress`。

## 第 8B 轮 Live verifier Windows Selector event-loop 入口修复契约（2026-08-12）

真实受控操作已证明历史 FINALIZED generation 的数据库 SSL mode reconcile 首次返回
`FEISHU_ONBOARDING_DB_SSL_RECONCILED`，精确重放返回
`FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED`；随后 `provision` 已越过配置门禁，但固定返回
`FEISHU_PROVISION_FAILED`，且没有产生 provisioning evidence。只读代码与平台事实确认当前 Windows 默认
event loop 为 Proactor，而 `scripts/verify_feishu_live.py` 直接调用 `asyncio.run`；仓库内 onboarding、public-S1
bootstrap 与 Dify tool ingress 已明确使用 Selector policy 兼容 psycopg async。本轮开发不读取或搜索真实
profile/凭据，不连接 PostgreSQL、飞书或 Dify，也不执行真实 provision、worker 或外部操作。

冻结以下最小修复：

- 只修改 live verifier 的 inner Python 入口：Windows 上必须在创建 `_run` coroutine 和调用 `asyncio.run` 前，
  通过公开 `asyncio.WindowsSelectorEventLoopPolicy()` 构造并安装 Selector policy；模块 import、outer launcher、
  非 Windows 与 live operation/repository 行为均保持不变；
- policy factory 不可用、构造失败或 `set_event_loop_policy` 失败时，统一返回既有固定
  `FEISHU_LIVE_OPERATION_FAILED` 与 exit 2，不创建 coroutine，不进入数据库/HTTP/SDK 路径，也不输出异常正文；
- 离线回归必须证明 Windows 顺序为 factory → set → runner，非 Windows 不构造/安装 policy，三类 policy
  失败均不调用 runner；CLI stdout/stderr 仍只有固定状态码。outer `run_feishu_live_verify.py` 的精确 profile、
  ambient environment 清洗和 child status allowlist 不改变，并由既有回归继续证明；
- 本轮不修改 provisioning repository、mapping、授权、profile、网络行为、Schema、migration、formal/Dify/Web
  或生产 worker。真实 provision 仅可在本轮独立 Review 通过后的受控轮次重试，TASK 保持 `in_progress`。

### 第 8B 轮实施与离线验证证据（2026-08-12）

- `scripts/verify_feishu_live.py` 新增无 import 副作用的 Windows policy 安装层；成功顺序固定为 policy factory →
  setter → async runner，非 Windows 直接进入 runner。policy 缺失、构造或设置异常均在 coroutine 创建前映射为
  `FEISHU_LIVE_OPERATION_FAILED`，exit 2，且 stderr 为空；
- 新增 6 项 entrypoint synthetic 回归；与既有 live verifier/outer launcher 组合定向：exit 0，36 passed。既有
  环境清洗、精确 `--env-file`、child status allowlist 与异常脱敏回归保持通过；
- 定向 Ruff：exit 0。首次直接对两个文件执行 mypy 因仓库模块发现方式把本地 package 识别为未带类型标记的
  installed module，exit 1；随后按仓库正式门禁执行 `mypy .`：exit 0，194 source files，无类型 finding；
- 全仓 Ruff：exit 0；只出现历史 ignored、ACL 不可读临时目录的 discovery warning。Feishu 离线矩阵：exit 0，
  401 passed、24 skipped、620 deselected；默认全量：exit 0，987 passed、100 skipped；skip 均为既有未启用
  TASK-003 PostgreSQL profile或当前 Windows 无符号链接权限；
- Feishu contracts 确定性导出 exit 0，tracked artifact 无漂移；artifact/contracts 回归 exit 0，69 passed。
  本轮未加载真实 profile/凭据，未连接 PostgreSQL/飞书/Dify，未执行真实 provision、SDK、worker 或网络；截至
  Round 8B 收口时，真实 provision 仍待独立 Review 后受控重试；
- 独立 Review 已审查完整 4 文件 diff，包含当时 untracked 的新增入口测试；复跑 live verifier/outer 定向：
  exit 0，36 passed；定向 Ruff exit 0；`mypy .` exit 0，194 source files；`git diff --check` 与新增文件
  Python 语法、UTF-8/BOM 检查均通过。最终 P0/P1/P2/P3 均 clear；截至该轮收口时，真实 provision 仍留待后续
  受控轮次。

## 第 8C 轮 Provision → Preflight 本地 profile transition 契约（2026-08-12）

真实受控 `provision` 首次返回 `FEISHU_PROVISIONED`，第二次精确重放返回
`FEISHU_PROVISION_REPLAYED`；脱敏 evidence 为 passed，expected/reused mappings 均为 3。直接运行
`preflight` 因 ignored profile 的 `FEISHU_LIVE_MODE` 仍为 `provision` 而固定返回
`FEISHU_LIVE_CONFIGURATION_INVALID`。仓库当前没有经审查的 live phase transition，operator 不得手工编辑
profile。本轮开发只使用 synthetic/Fake，不读取或搜索真实 profile/凭据，不连接 PostgreSQL、飞书或 Dify，
也不执行真实 transition/preflight/SDK/worker/network。

冻结以下最小边界：

- 新增固定命令 `prepare-preflight` 的独立本地入口；outer 不接受路径或其它命令，只检查精确
  `.env.task011a.local` 为普通、非 reparse、单 hardlink 且 Git ignored，再以既有 ambient environment 清洗和
  精确 `uv --env-file` 启动 inner；
- inner 只接受 `APP_ENV=feishu_worker`、live verify/onboarding gate 精确为 true、worker/outbound 精确为 false，
  且 live mode 为首次 `provision` 或 exact replay 的 `preflight`。migration/runtime DB、runtime role 与完整
  target 必须同时通过既有 `FeishuLiveSettings` 校验；migration/runtime URL 与 role 还必须通过 TASK-011A
  专用 loopback `imaging_business_test` 门禁，二者派生的有效 SSL mode 必须一致并等于 `DB_SSL_MODE`；profile
  的受控字段须与 inner environment 精确一致；
- 只读取固定 ignored `tests/artifacts/task011a-live/provision.json`。文件必须位于固定 workspace、普通非
  symlink/reparse、单 hardlink、大小有界、UTF-8 strict 且符合严格 `task011a.feishu-live.v1` Schema；只接受
  `mode=provision`、passed、`FEISHU_PROVISIONED|FEISHU_PROVISION_REPLAYED`，mapping counts 与当前 target
  expected count 精确守恒，且 `target_sha256` 精确一致。未知字段、旧 target、失败 evidence 或其它计数/hash
  漂移均 fail closed；
- transition 必须通过既有 `OnboardingPrivateStore` 读取完整且内部一致的 FINALIZED session/evidence，确认 App ID
  与 `profile_sha256`；不能只相信 live provision evidence 的 target hash。更新先用既有 profile recovery 处理
  可证明的中断，再在 profile lock 内以 snapshot SHA-256 做 CAS。首次 `provision` 的完整 profile 字节 hash
  必须等于 FINALIZED generation hash；exact replay 的 `preflight` profile 仅把 mode 反向恢复为 `provision` 后，
  完整字节 hash 也必须等于该 hash。任何 DB/ID/Secret/注释/换行/非托管字节漂移均 fail closed；首次只把
  `FEISHU_LIVE_MODE=provision` 改为 `preflight`，exact replay 在锁内证明后不写文件。
  App Secret、App/外部/内部 ID、DB 配置、注释、换行和非托管行逐字节保留；不修改 onboarding FINALIZED
  session/evidence/hash；
- CLI 只输出 `FEISHU_LIVE_PROFILE_PREFLIGHT_READY`、`FEISHU_LIVE_PROFILE_PREFLIGHT_REPLAYED` 或
  `FEISHU_LIVE_PROFILE_PREFLIGHT_FAILED`，stderr 为空。成功只允许 operator 随后独立运行既有 `preflight`，
  本入口自身不创建 DB/HTTP/SDK/worker，也不执行 provisioning/preflight；
- synthetic 回归覆盖 default-off、outer scrub/status allowlist、配置与 evidence 文件安全、target/hash/count/
  status 漂移、CAS race、profile recovery、逐字节保留、exact replay 与异常脱敏。本轮不改 repository、mapping、
  权限、Schema/migration、formal/Dify/Web 或生产 worker；TASK 保持 `in_progress`。

### 第 8C 轮实施与离线验证证据（2026-08-12）

- 新增固定 `scripts/run_feishu_live_profile.py prepare-preflight` outer/inner 入口、严格本地 provision evidence
  校验与 profile phase service；`AtomicProfileUpdater` 在既有 ACL、profile lock、CAS、journal、same-volume replace
  边界内只转换 live mode。首次成功、两类 provision 成功 evidence、profile-first journal 恢复、exact replay、
  CAS/活跃锁、profile/environment 漂移、未知/失败/旧 target/count/hash evidence、编码/大小/hardlink/reparse/
  ignore、ambient scrub、child status 与异常脱敏均由 synthetic 回归覆盖；
- 独立 Review 发现 provision evidence 的 target hash 不包含数据库/profile generation，旧实现可能在 DB/role 或
  其它 profile 字节漂移后仍切换 mode。修复后，transition 必须读取并复核完整 FINALIZED generation，且在
  profile lock 内证明当前 provision 字节或 preflight 单字段 predecessor 与 FINALIZED hash 精确一致；TASK-011A
  专用数据库目标与 SSL mode 门禁同步前置。新增 DB URL/role、注释、非托管字节、FINALIZED hash/App/state/
  evidence 漂移反例，均在写 profile 前固定失败；
- `uv --cache-dir <workspace-cache> run --no-sync pytest tests/api/test_feishu_live_profile.py
  tests/api/test_feishu_live_verify.py tests/api/test_feishu_onboarding_state.py tests/scripts/test_verify_feishu_live.py
  -q -p no:cacheprovider --basetemp <workspace-basetemp>`：exit 0，124 passed；
- `uv --cache-dir <workspace-cache> run --no-sync pytest tests/api tests/contracts tests/database tests/scripts
  -k feishu -q -p no:cacheprovider --basetemp <workspace-basetemp>`：exit 0，438 passed、24 skipped、
  620 deselected；skip 仅为未启用的 TASK-003 PostgreSQL profile 与当前 Windows 无符号链接创建权限；
- `uv --cache-dir <workspace-cache> run --no-sync python scripts/export_feishu_contracts.py`：exit 0，tracked
  artifacts 无漂移；随后 Feishu artifact/contracts：exit 0，15 passed；本轮未改变公开 Schema；
- `uv --cache-dir <workspace-cache> run --no-sync ruff check .`：exit 0；仅报告既有 ACL 不可读临时目录的
  discovery warning，受管源码全部通过。`uv --cache-dir <workspace-cache> run --no-sync mypy .`：exit 0，
  197 source files；默认离线全量：exit 0，1024 passed、100 skipped；
- 精确 6 个变更文件 UTF-8 strict 为 0 invalid、0 BOM，新增敏感模式匹配为 0，`git diff --check` exit 0。
  未读取/搜索真实 profile 或凭据，未连接 PostgreSQL/飞书/Dify，未运行真实 transition/preflight/SDK/worker/
  network；无 OpenAPI、前端 contract 或 Web 变更，因此未运行前端门禁；
- 独立 Review 审查完整 6 文件 diff，初审发现并已修复 FINALIZED predecessor/DB gate P1；独立复跑定向
  124 passed，定向 Ruff pass。单文件 mypy 曾触发仓库已知的 `import-untyped` 模块发现路径问题，正式
  `mypy .` exit 0，197 source files；`git diff --check` exit 0，最终 P0/P1/P2/P3 clear；
- 独立 Review 后的真实受控执行中，`prepare-preflight` 连续两次均固定返回
  `FEISHU_LIVE_PROFILE_PREFLIGHT_REPLAYED`；该结果只证明各次执行时 profile 已处于 preflight 状态，且反向
  predecessor 可证明属于同一 FINALIZED generation，不据此臆测首次 phase 切换发生的原因。随后
  `run_feishu_live_verify.py preflight` exit 0，固定返回 `FEISHU_PREFLIGHT_PASSED`，并生成 ignored preflight
  evidence；未记录 hash、ID、路径或凭据内容。TASK 仍保持 `in_progress`。

## 第 8D 轮 Preflight → Connection Smoke 本地 profile transition 契约（2026-08-12）

本轮只增加默认不自动执行的固定本地 phase transition，不运行 preflight、worker、SDK、数据库或网络。operator
在真实 `FEISHU_PREFLIGHT_PASSED` 后必须使用无路径参数命令 `prepare-connection-smoke`，禁止手工编辑 ignored
profile。outer 继续只接受精确 `.env.task011a.local`，执行普通非 reparse、单 hardlink、Git ignore 与 ambient
environment 清洗门禁；CLI stdout 只允许 `FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_READY`、
`FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_REPLAYED` 或固定失败码，stderr 必须为空。

- inner 必须读取并验证完整一致的 FINALIZED onboarding session/evidence、App ID 与 `profile_sha256`；同时重验
  TASK-011A 专用 loopback `imaging_business_test` migration/runtime URL、runtime role 与有效 SSL mode；
- 只读取固定 ignored `tests/artifacts/task011a-live/preflight.json`。文件必须沿用 8C 的 bounded fd snapshot、
  UTF-8 strict、普通非 reparse、单 hardlink与父目录安全边界；只接受严格 Schema、`mode=preflight`、passed、
  `FEISHU_PREFLIGHT_PASSED`、revision=`0010_task011a_public_s1_audience`，且 expected/active mappings 与当前
  target 一致、grant checks/valid grants 均为 42、其余计数为零、唯一 `target_sha256` 与当前 target 一致；
- update 前先恢复可证明的既有 profile journal，再在同一 profile lock 内以完整字节 SHA-256 做 CAS。首次只接受
  `preflight,false,false`，并证明把 mode 反向恢复为 `provision` 后的完整字节 hash 等于 FINALIZED hash；随后一次
  原子替换只把 mode 改为 `connection-smoke`、worker 改为 true，outbound 保持 false。exact replay 只接受
  `connection-smoke,true,false`，反向恢复 mode=`provision`、worker=false 后必须等于同一 FINALIZED hash，证明后
  不写文件；任何 DB、ID、Secret、注释、换行、非托管字段或其它 phase 字节漂移均 fail closed；
- transition 不修改 onboarding generation，不启动 worker/SDK/HTTP/数据库/网络。READY/REPLAYED 只表示 profile
  已准备好，随后仍须由独立受控命令运行限时 `connection-smoke`；进程存活只能得到 INCONCLUSIVE，提前退出为
  FAILED，不能冒充已连接；
- synthetic/Fake 回归必须覆盖首次、重放、逐字节保留、profile journal 恢复、CAS/活跃锁、preflight evidence
  各字段漂移、FINALIZED/generation/DB/phase 漂移、outer scrub/status allowlist 与异常脱敏。本轮不改数据库、
  mapping、formal、Dify、Web 或生产 worker 语义，TASK 保持 `in_progress`。

### 第 8D 轮实施与离线验证证据（2026-08-12）

- 扩展固定 `run_feishu_live_profile.py` 入口与既有 `AtomicProfileUpdater`，新增
  `prepare-connection-smoke`。实现复用同一 bounded evidence reader、FINALIZED generation 校验、TASK-011A
  数据库/role/SSL 门禁、profile lock/CAS/journal 与完整字节 predecessor 证明；首次只原子改 mode/worker，重放
  不写文件，outbound 始终为 false；
- synthetic 回归覆盖首次/重放、Secret/注释/换行/非托管行逐字节保留、profile-first journal 恢复、CAS/活跃锁、
  固定 evidence 的 Schema/mode/outcome/status/revision/count/hash 漂移、缺失/编码/大小/hardlink/ignore、FINALIZED
  hash、DB/role/SSL、phase 与可选 worker 字节漂移，以及 outer command/status allowlist 与异常脱敏；
- 定向 `pytest tests/api/test_feishu_live_profile.py tests/api/test_feishu_live_verify.py
  tests/api/test_feishu_onboarding_state.py tests/scripts/test_verify_feishu_live.py`：exit 0，155 passed；
- Feishu 全域 `pytest tests/api tests/contracts tests/database tests/scripts -k feishu`：exit 0，469 passed、
  24 skipped、620 deselected；skip 仅为未启用的 TASK-003 PostgreSQL profile 与当前 Windows 无 symlink 权限；
- `scripts/export_feishu_contracts.py`：exit 0，tracked artifact 无漂移；首次 contract 命令引用一个仓库中不存在的旧
  文件名，exit 1 且未运行测试，纠正为实际三个 Feishu contract 文件后 exit 0，69 passed；
- `ruff check .`：exit 0；正式 `mypy .`：exit 0，197 source files；默认离线全量：exit 0，1055 passed、
  100 skipped；
- 最终 diff 精确为 6 个 tracked 文件、909 insertions/56 deletions；UTF-8 strict 0 invalid、0 BOM，个人绝对路径、
  private key、非 synthetic DSN/飞书 ID 与无法解释的 Secret 赋值匹配均为 0，`git diff --check` exit 0；
- 本轮没有运行真实 profile、preflight、connection smoke、worker、SDK、PostgreSQL 或任何网络，也未访问飞书/
  Dify。真实执行与连接结果继续留待下一受控步骤；TASK 保持 `in_progress`；
- 独立 Review 审查完整 6 文件，独立复跑定向 155 passed、Ruff pass、正式 `mypy .` 197 source files pass，
  `git diff --check` pass；审查发现并已修复 1 个 P2（第 8C 轮真实执行时态陈旧），最终 P0/P1/P2/P3 clear。
- 独立 Review 后的真实受控执行中，`prepare-connection-smoke` 首次固定返回
  `FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_READY`，精确重放固定返回
  `FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_REPLAYED`；随后限时 `connection-smoke` 固定返回
  `FEISHU_CONNECTION_INCONCLUSIVE`。该结果不是失败：worker 在监督窗口内未提前退出并已被父进程清理，但官方 SDK
  没有公开初连信号，故不宣称连接成功。本机 ignored connection-smoke evidence 已生成，未记录任何原始值。

## 第 8E 轮真实消息 E2E 会话准备与受监督 worker 契约（2026-08-12）

本轮只用 synthetic/Fake 实现三个固定无路径入口：`prepare-message-e2e` 原子准备一代短期 challenge 与
`message-evidence,true,true` profile；`run-message-e2e` 以前台父进程限时监督精确 profile worker、轮询已提交
PostgreSQL 事实并在所有出口清理子进程；`rollback-message-e2e` 显式关闭 outbound、恢复 connection-smoke predecessor
并清理短期 generation。开发实施阶段不读取真实 profile、不连接数据库/SDK/网络，也不运行真实
入口。CLI 仅允许固定状态码，challenge 明文、原始 ID、URL、DSN、凭据、消息正文与异常正文不得进入 stdout、
stderr、日志或公开 evidence。

- prepare 必须重验完整一致的 FINALIZED onboarding generation、TASK-011A 专用数据库/role/SSL、当前
  `connection-smoke,true,false` predecessor，以及严格 ignored connection-smoke evidence：mode 精确、outcome
  inconclusive、状态 `FEISHU_CONNECTION_INCONCLUSIVE`、revision/count/target hash 一致且消息计数为零；
- 每代以 CSPRNG 生成两条不同的 32..64 位小写十六进制 nonce，且不得与 discovery 的两条 nonce 相等。可信 UTC
  `issued_at` 与 30..900 秒窗口固定后不得重放延长；展示文件固定为 `.task011a-local/live-challenges.txt`，只保存
  direct/group 精确挑战、过期时间和“群内必须明确 @机器人”的本地提示，受既有私有 ACL/普通文件/单 hardlink/
  Git ignore/原子替换边界保护；
- live-session/recovery/lock 绑定 onboarding generation、predecessor/final profile hash、challenge hash 与 expiry。
  在同一 live lock 下先安全暂存 challenge/session 与恢复标记，再以 profile lock/CAS 原子替换仅允许的 phase、
  worker、outbound、nonce 与时间字段，最后以 live session 作为 commit marker；任一崩溃点必须可精确续做，重放不得
  生成新 nonce、延长 TTL 或合并两代；
- supervisor 只接受完整 committed live session 与精确 `message-evidence,true,true` profile。父进程同时持有飞书
  worker 与无 HTTP formal dispatcher companion；后者只把 original checkout 固定 `.env.task005c.local` 作为
  `uv --env-file` 参数且不由当前进程读取，并在启动消费前只读证明同一受控 DB/tenant/principal。只读轮询既有
  message-evidence repository/domain gate；direct 与 internal group 明确 @ 两路均通过后才原子写既有脱敏 evidence
  并返回 PASS。总 deadline 约束每次 probe；正常可查询但两路未齐才是 INCONCLUSIVE，probe/数据库异常或任一 runtime
  早退为 FAILED；Ctrl-C/异常/正常返回都必须先清理两个 runtime，再 bounded dispose engine；最外层也持有进程组并
  清理 inner descendants，不建立后台 PID 管理；
- challenge 仅是 E2E 探针，不放宽同 tenant/user sender、群内明确 @、S1、formal、幂等、审计、卡片、确定性评分
  或公开投影边界。终止 supervisor 只清理进程；后续仍须用独立受控 rollback transition 关闭 worker/outbound。
  TASK 保持 `in_progress`，真实消息 E2E 留待独立 Review 后的受控步骤。

### 第 8E 轮实施与集中离线验证证据（2026-08-12）

- 新增固定 `prepare-message-e2e`、`run-message-e2e` 与 `rollback-message-e2e` 路径：accepted ingress 在 formal
  public text 规范化后更新 content SHA-256，使 direct 与明确 @群聊均可被 evidence 精确关联；prepare 复核
  FINALIZED/DB/connection evidence，使用
  私有 live-session/recovery/lock 和 profile CAS 生成不可延长 challenge generation；supervisor 以前台句柄启动精确
  profile worker 和固定 TASK-005C formal dispatcher companion，只读轮询既有 message evidence，并在
  PASS/INCONCLUSIVE/FAILED/Ctrl-C 所有出口执行 bounded terminate→kill 与 engine dispose；live lock 只回收经 ACL port
  证明 stale 的锁，rollback 在 live/profile 双锁与 CAS 下支持 profile-first 崩溃续做及新代重建；
- 修复独立 Review 提出的 P1/P2 后，最小定向 `pytest tests/api/test_feishu_live_e2e.py tests/api/test_feishu_live_profile.py
  tests/api/test_feishu_live_verify.py tests/api/test_feishu_public_authorization.py`：exit 0，116 passed；覆盖规范化 hash、
  session-last/profile-first 崩溃续做、stale/active lock、精确重放不重新取随机数、双 runtime、probe timeout/取消、
  Secret/非托管 profile 字节保留、固定 launcher、Windows Selector 顺序、成功/超时/早退与 terminate→kill；
- 变更 Python 定向 Ruff：exit 0；正式 `mypy .`：exit 0，200 source files；`git diff --check`：exit 0；
- 本次集中修复仅补跑 10 个受影响 source 的定向 mypy：exit 0；按用户加速指令未重复运行全仓 mypy、Feishu 全域、
  contracts 或默认全量，这些留给独立 Review 统一执行；
- 按集中交付指令，本轮开发侧暂不重复运行 Feishu 全域、contracts 与默认全量，交独立 Review 后只统一运行一次。
  未读取或搜索真实 profile/private generation，未连接 PostgreSQL、飞书、Dify 或网络，未启动真实 worker；TASK 仍
  为 `in_progress`。
- 独立 Review 在不读取 formal profile 内容的真实路径门禁中发现其结构与 ignore 均有效但 ACL 非私有，导致
  `run-message-e2e` 在启动 dispatcher 前固定失败。本轮增加固定 `harden-formal-profile`：只对 Git common-dir
  锚定的 original checkout `.env.task005c.local` 执行 owner/regular/non-reparse/single-link/size/ignore 门禁并复用现有
  DACL harden；精确私有状态重放不再写，任何失败只输出固定码。真实操作顺序同步收紧为 prepare→本机查看 challenge
  →ACL harden→先启动前台 supervisor→在监督窗口内发送 direct/group（群明确 @）→结束后 rollback，禁止先发挑战。
- 2026-08-13 受控本机执行未读取或输出 profile 内容：固定 harden 首次返回
  `FEISHU_FORMAL_PROFILE_ACL_HARDENED`，resolver 固定状态为 PASSED，精确重放返回
  `FEISHU_FORMAL_PROFILE_ACL_REPLAYED`。增量 synthetic ACL/CLI 定向 14 passed；完整 Round 8E 受影响定向更新为
  120 passed，变更 Python Ruff 与 10-source mypy 通过，`git diff --check` 通过。该证据只关闭启动 formal dispatcher
  前的 ACL 阻塞，尚未运行真实 `run-message-e2e`，不代表消息 E2E 已接通。

### 第 8E 轮真实 worker 子进程事件循环 P1 修复（2026-08-13）

- 真实 `run-message-e2e` 两次在用户完成两路 challenge 前约 10..30 秒固定 FAILED；关键时序为 supervisor 稳定约
  10 秒后只发送 direct，尚未发送 group，worker 即输出固定 `FEISHU_OUTBOUND_WORKER_FAILED`，formal dispatcher 保持
  存活，随后按契约 rollback 并销毁旧 generation。固定脱敏诊断只记录 `InterfaceError`、SQLSTATE=NONE 与
  `list_projectable_ingress_ids` 帧，不读取/输出 profile、DSN、ID、正文或凭据；
- 根因是 `run_feishu_message_e2e.py` 只为 inner 父进程安装 Windows Selector policy，而 supervisor 再创建独立
  `python scripts/run_feishu_worker.py` 子进程；event-loop policy 不跨进程继承，真实 worker 的
  `AsyncioThreadBridge` 仍使用 Windows 默认 Proactor。connection-smoke 期间 outbound=false，未运行 async PostgreSQL
  polling；message-evidence,true,true 在首条 direct 提交并触发 projection cycle 后才暴露 psycopg `InterfaceError`；
- 最小修复只在 `run_feishu_worker.py` 中、任何 worker/runtime import 前安装
  `WindowsSelectorEventLoopPolicy`；factory/构造/set 失败固定输出 `FEISHU_WORKER_EVENT_LOOP_POLICY_FAILED` 并停止，
  非 Windows 行为不变。该错误无 SQLSTATE 且由不兼容 loop 确定性触发，不增加宽泛异常吞噬或重试；非 retryable
  repository 错误仍 fail-fast；
- 同时修正事务时序：accepted formal Command/ingress 先完成 UoW commit，成功后才 wake outbound；commit 失败不得
  wake，确保 discovery/projection 只观察 PostgreSQL 已提交事实。新增 Windows subprocess 真实入口形态、Selector
  bridge、首条已提交 direct wake→projection cycle 与双 runtime pending soak 回归；历史 challenge 已作废，不得复用；
- 最小门禁：变更 Python Ruff exit 0；`mypy scripts/run_feishu_worker.py src/imaging_domain/feishu_service.py` exit 0，
  2 source files；`pytest` 定向四文件 exit 0，59 passed（其中首条 accepted direct→commit→wake→bridge projection
  集成路径单独复跑 3 passed）；`git diff --check` exit 0。未重新加载真实 profile、连接数据库/飞书/Dify 或运行
  新一代 E2E；host 侧此前的固定脱敏诊断只用于根因证明；
- 本轮修复后仍须生成新一代 challenge 并受控复跑真实 direct/group、final card、幂等和 evidence；TASK 保持
  `in_progress`，不得把 host 诊断或离线测试冒充真实消息 E2E。

### 第 8E 轮 Dify dispatch 中断恢复与 E2E drain 修复（2026-08-13）

- 后续受控聚合证据只记录固定状态：p2p Job 为 `succeeded`、attempt=1/3，DifyTurn 为 `completed`；group
  ingress 与 initial/final card 均已投递，但 Job 为 `failed`、attempt=2/3，DifyTurn 为 `failed`，唯一安全错误码为
  `DIFY_POST_ALREADY_STARTED`。代码复核确认 Feishu Conversation ID 已包含 tenant/app/chat type/chat/principal，
  p2p 与 group 没有共享本地 Conversation 或 provider user；
- 根因是上一监督周期终止 formal dispatcher 时，group 的一次性 Dify POST 已进入 durable `dispatching`，但 Job
  尚未终结。租约到期后第二次 claim 正确拒绝重复 POST，却被通用失败路径改写成普通业务 `failed`。修复后，任何
  已非 `pending` 的同一 DifyTurn 都绝不再次调用 provider；当前 fenced claim 原子终结为
  `dead/DIFY_DISPATCH_OUTCOME_UNKNOWN`，DifyTurn 保持 `dispatching` 作为上游结果未知的审计事实，并追加唯一
  `conversation.answer.failed(status=dead)` 以保证同一张卡最终显示“处理未完成”。该状态只能受控人工核对，不自动
  POST、不新建 Command，也不以无限重试或租户级串行化掩盖；
- message E2E supervisor 在只读 evidence 首次发现任一路已有唯一 Job、但尚无 final delivery 时，只增加一次固定
  120 秒 formal drain；该预算覆盖单 worker 串行处理两个正式任务的 `2 * 45` 秒 gateway timeout，并保留 30 秒最终
  事实/卡片投递余量，外层监督上限同步包含该窗口，成功时提前结束。正常可查询但两路未完成仍返回 `INCONCLUSIVE`，任一 runtime
  早退或 evidence 异常仍为 `FAILED`。该历史轮的 message-evidence PASS 还要求唯一 Job `succeeded`；失败 Job
  即使已投递最终失败卡也不计入当时的真实 E2E 成功，后续语义以第 8F 轮冻结为准；
- 离线回归覆盖 p2p/group Conversation 隔离与同 message replay、attempt=2 的 durable dispatching turn 不二次
  调用 gateway且转为 outcome-unknown、失败仍形成最终卡片事件，以及超过原 challenge deadline 后的单次有界 drain。
  真实 PostgreSQL 恢复测试已写入受控 profile 测试集，但本开发轮未加载 profile、未访问数据库/飞书/Dify，也未启动
  新一代 supervisor；真实 direct/group E2E 仍待独立 Review 后授权复测，TASK 保持 `in_progress`。
- 离线门禁：受影响 Ruff 与全仓 Ruff 均 exit 0；`mypy .` exit 0，201 source files；定向 API/Feishu/live/formal
  recovery 测试 exit 0，79 passed、20 skipped，skip 全部为未启用 TASK-003 PostgreSQL profile；`git diff --check`
  exit 0。凭据模式扫描只命中既有 synthetic fixture/空 `.env.example` 占位与字段名，未新增真实值、个人路径或外部 ID。
- 独立 Review 发现原 60 秒 drain 无法覆盖固定双 challenge 在单 worker 下最坏 90 秒串行 gateway 时延及最终投递，存在再次
  中断第二个一次性 POST 的 P1。修复将单次固定 drain 与外层上限同步冻结为 120 秒；确定性回归令 direct/group 各有一个
  Job，并在原 1 秒 deadline 后、超过旧 60 秒且小于新预算时才 PASS，证明旧预算会提前结束而新预算可完整排空。本修复仍未
  启动真实 profile，真实 E2E 状态不变。
- 本次 P1 窄修门禁：受影响 Ruff exit 0；正式 `mypy .` exit 0，201 source files；live E2E 定向 exit 0，16 passed；
  `git diff --check` exit 0。一次过窄的两文件 mypy 调用因仓库包解析为 `import-untyped` 而 exit 1，未作为最终门禁；没有
  加载 profile、连接真实服务或运行真实 supervisor。

### 第 8E 轮 child 早退归因与不中断 formal 恢复（2026-08-13）

- 新一代受控实测由 Review 在 supervisor 稳定后准确发送 p2p 一条、内部群结构化明确 @机器人一条；发送后 supervisor 立即
  固定 FAILED 并清理。rollback 后只读聚合事实为：p2p Job `succeeded`、attempt=1/3、final/delivered；group Job
  `running`、attempt=1/3、retrieving/delivered、error NONE。该证据证明 ingress、群 @、initial/progress card 与 p2p
  formal 已通，也证明旧 supervisor 在 group formal 尚未终态时因任一 child 早退而终止健康 companion，可能再次制造
  interrupted dispatch；本轮不读取 profile/ID/正文，也不恢复或重发当前 group Dify turn；
- 历史 child stdout/stderr 按既有安全边界为 DEVNULL，无法事后证明退出角色，禁止猜测。修复后 supervisor 只按 child 角色与
  returncode 成功/失败类别映射固定 `WORKER_STOPPED/WORKER_FAILED/DISPATCHER_STOPPED/DISPATCHER_FAILED` 状态；不把原始
  returncode、异常、正文、ID 或凭据写入 CLI/evidence。outer/inner 只接受这些固定失败码；
- 本地锁定 SDK 1.7.1 源码核对表明：`start()` 通过长期 `_select` 阻塞；短暂 receive 断线由 SDK `auto_reconnect` 处理，handler
  异常在 SDK task 边界内收敛。构造 client 现显式冻结 `auto_reconnect=True`；`start()` 返回或抛错仍是异常 process exit，
  不调用私有 stop/connection API。E2E supervisor 只允许一次完整 worker 进程重启，保证 bounded；formal dispatcher 不重启，
  避免对已 `dispatching` 的一次性 Dify POST 二次调用；
- worker 早退时不再立即终止健康 dispatcher：先原位保留 formal process，再启动至多一个 replacement worker。若已有任一路唯一
  Job 且尚无 final delivery，仍只授予既有一次 120 秒 drain；replacement worker 从 PostgreSQL 已提交事实恢复投影/投递。
  worker 第二次失败时，只要 formal 仍 in-flight 就等到该 drain 或可证明不再 in-flight，再返回固定 worker 失败码并按既有
  bounded cleanup；dispatcher 早退则固定失败且绝不自动重启。正常超时仍为 `INCONCLUSIVE`，显式 rollback 契约不变；
- deterministic 回归覆盖：双 ingress 后首个 worker 早退、同一个 formal dispatcher 未被中断、worker 只重启一次后两路 final
  evidence PASS；worker 持续失败时 formal 先完成受限排空再固定失败；dispatcher 只构造一次，因而 supervisor 不会触发第二次
  Dify POST；dispatcher 早退固定归因并清理 worker。该离线修复尚未启动真实 profile、数据库或网络，真实 group Job 保持只读
  现状，须后续受控核对，不得盲目重发。
- 离线门禁：受影响 5 个 Python 文件 Ruff exit 0；正式 `mypy .` exit 0，201 source files；live E2E + SDK runtime 定向
  exit 0，43 passed；既有 reclaimed-dispatching 禁止二次 POST 与 autonomous outbound 恢复节点 exit 0，2 passed；
  `git diff --check` exit 0。未运行真实 profile、PostgreSQL、飞书、Dify 或 supervisor。

### 第 8E 轮 outbound 短暂仓储恢复与 Dify 失败栅栏（2026-08-13）

- Review 后的受控聚合证据为：p2p/group 均 accepted、formal attempt=1 且 final card delivered；p2p Job succeeded，
  group Job failed/error `PROVIDER_FAILURE`、Dify turn failed 且无 provider binding；supervisor 在一次 worker restart 后返回固定
  worker failure。rollback 后 outbound=false 的 connection-smoke 整窗口存活，数据库聚合事实已排空 projectable/
  pending/lease。该证据只将范围缩小至 outbound=true cycle，具体异常类别仍待新增固定退出码的真实复测；
  有限 retry 是对明确 retryable 仓储错误的防护，不是已证实根因。该证据不支持放宽 WS、卡片投递或 Dify 防重；
- outbound worker 现仅对 `RepositoryError.retryable=true` 做固定小预算、指数且有上限的进程内恢复；
  成功 cycle 重置计数，stop/wake 可立即打断 backoff。预算耗尽、非 retryable 仓储错误、卡片错误或未知异常
  仍 fail-fast。worker 子进程以固定数字退出类别让 supervisor 脱敏区分 `WS_*` 与 `OUTBOUND_*`，不开 PIPE、
  不读 SDK raw log；
- formal dispatcher 在 Dify turn 持久化为 `dispatching` 后，将网络错误、gateway timeout 与响应流中断固定栅栏为
  `DIFY_DISPATCH_OUTCOME_UNKNOWN`：turn 保持 dispatching、Job 进入 dead，禁止自动二次 POST。已完成响应后的结构/
  引用/绑定 DomainError 可终结 failed，但只持久符合固定格式与长度白名单的 code；message/details/
  exception 不进入 Job、turn、审计或日志；
- 最小离线验证：定向 Ruff exit 0；定向 mypy 11 source files exit 0；四个受影响测试集筛选回归
  exit 0，24 passed/51 deselected，包含 retry budget/reset/stop、固定退出归因、Dify network/timeout outcome-unknown 与
  terminal DomainError safe code。本轮未运行真实 profile、PostgreSQL、飞书或 Dify，上述修复尚未真实复测；
  TASK 保持 `in_progress`。

### 第 8F 轮技术 challenge 终态证据与 formal 安全错误分类（2026-08-13）

- 独立 Review 完成新一代受控 message E2E 并无条件 rollback；supervisor 固定结果为
  `FEISHU_LIVE_MESSAGE_E2E_INCONCLUSIVE`。只读聚合证据显示 p2p/group 均 accepted/command_submitted、formal attempt=1、
  final card delivered；p2p Job `failed/DIFY_STREAM_INVALID`，group Job `failed/PROVIDER_FAILURE`；两个 Dify turn 均 failed、
  无 capability/intent/provider binding。因此 WS、权限、群 @、入站与失败卡投递已由该技术探针贯通，语义
  回答成功未通过；本开发轮不读取 profile/ID/正文/provider raw，也不重放真实消息；
- `DIFY_STREAM_INVALID` 是 adapter 拋出的安全 `DomainError.code`，通过固定格式白名单后可精确持久。历史
  `PROVIDER_FAILURE` 是旧 generic/unsafe-code fallback；在不保存 raw 异常的正确安全边界下，无法事后证明其更细
  类别。修复后 DomainError/RepositoryError 只有命中代码内有限安全枚举的固定码才能原样持久；仅具有
  `DIFY_`/`PROVIDER_` 前缀或大写格式并不构成白名单，`_fail_claim` 入口会再次按同一枚举校验。未知、非枚举
  DomainError/RepositoryError 与其它异常按本地可信阶段分为 `COMMAND_PROCESSING_FAILED` 或
  `OUTPUT_PROCESSING_FAILED`。message/details/exception/provider raw 均不持久；网络、timeout 与 stream incomplete 仍进入
  `DIFY_DISPATCH_OUTCOME_UNKNOWN`，不允许二次 POST；
- 冻结 message-evidence 为“技术 challenge 传输闭环”：direct/group 各需唯一 accepted ingress/Command/Job/card，
  Job 必须为 `succeeded`，或为带固定安全 error code 的 `failed/dead`，且 final/delivered 与 append-only attempt
  齐全。公开 evidence 新增 direct/group terminal/succeeded/failed 计数，不写 error code 原值。技术 challenge 的
  safe failure 可证明 Feishu/formal/失败卡通道闭环，但不冒充自然语言业务成功；领导演示的知识问答/
  AG23 仍必须 Job `succeeded`、授权结果与 Citation/边界完整；
- 定向回归覆盖安全终态/非终态/非法及伪敏感大写 code、两路 safe failure 的 transport PASS 与分列计数、Domain/Repository/
  generic 阶段安全码、既有 Dify outcome-unknown 栅栏与 Schema 导出。本轮仍待独立 Review 和新一代受控真实复测；
  TASK 保持 `in_progress`，不更新 MASTER_PLAN 完成状态。
- 开发门禁：变更 Python 的 Ruff 通过；正式 `mypy .` 通过（203 source files）；formal/Feishu live E2E/Dify adapter/
  offline formal/Feishu contract 定向共 132 passed；Feishu contract 确定性导出后 drift 回归 12 passed；
  `git diff --check` 通过。本轮未加载 profile、未访问 PostgreSQL/飞书/Dify，也未发送消息；以上均为离线证据，
  仍需独立 Review 与新一代受控真实 challenge 验证新的 transport-only 判定。

### 第 8G 轮 AG23 正式 Dify 输出的有限脱敏诊断（2026-08-13）

- 独立 Review 的受控真实联调已 rollback 且清理全部临时进程。技术 challenge 的 p2p 为 accepted、Job succeeded、
  final/delivered；group 为结构化明确 @、accepted、Job failed/`PROVIDER_FAILURE`、final/delivered，按第 8F 轮
  transport-only 契约闭环。supervisor 同时受到 UI 中断信号污染，不作为业务失败证据；
- 领导演示自然语言中，私聊“项目建设目标” accepted、Job succeeded、final/delivered；群聊结构化明确 @ 的
  CN5C AG23 基础档位问题 accepted，但 Job failed/`DIFY_STREAM_INVALID`、final/delivered，最近 Dify turn failed
  且没有 provider binding。该聚合证据证明飞书、权限、群 @、formal 与最终卡片链路可用，AG23 领导演示仍因
  正式 Dify 业务分支输出未通过严格 wrapper 而失败；不得把 transport PASS 当作 AG23 业务成功；
- 静态追踪显示 `DIFY_STREAM_INVALID` 可来自 SSE UTF-8/JSON/event/task/message-end/metadata/retriever/workflow
  等协议门禁，也可来自正式 `outputs.answer` 的唯一字段形状、answer JSON、envelope 顶层形状、严格 Pydantic
  校验、assistant payload 缺失或 task ID 缺失。仓库蓝图冻结 `22_业务输出封装 → 99B_业务回答` 必须输出与知识
  分支相同的 `formal-chat-output.v1`，但没有 node22 的可执行 Code artifact；因此仓库只能把最可能范围缩到
  AG23 业务 wrapper，不能证明线上具体字段错误，也不能据此猜测修改 Dify 或放宽 Schema；
- 既有 `DomainError.details.reason` 已使用有限内部 reason 区分上述结构门禁，但 formal Job 只持久宽泛
  `DIFY_STREAM_INVALID`，真实失败后无法安全定位。本轮仅把正式模式下的
  `FormalAnswerOutputShape`、`FormalAnswerJson`、`FormalAnswerEnvelopeShape`、
  `FormalAnswerEnvelopeValidation`、`AssistantPayloadMissing` 与 `TaskIdMissing` 映射为六个有限固定诊断码；
  workflow data/outputs 与重复 workflow finished 归入 output-shape 码，其它协议异常仍为
  `DIFY_STREAM_INVALID`。这些码加入同一有限持久化白名单；message/details/raw/ID 不进入 Job、evidence 或日志；
- 本轮不改变 `DifyFormalAnswerEnvelope`、Citation、result binding、授权、确定性 AG23 计算、outcome-unknown
  防二次 POST或第 8F transport 契约。下一次受控 AG23 复测必须以 Job `succeeded`、授权 snapshot、边界说明与
  final/delivered 为领导演示通过条件；若仍失败，只记录新的固定诊断码并回到对应节点修复。
- 离线开发门禁：变更 Python 的 Ruff 通过；正式 `mypy .` 通过（203 source files）；Dify SSE/orchestration/
  formal adapter、dispatch fence、formal API 与 Feishu evidence 定向 169 passed；`git diff --check` 通过。
  本轮未加载 profile、未访问 PostgreSQL/飞书/Dify、未读取 provider raw，也未启动 worker；真实 AG23 诊断码
  复测与线上 node22 修正仍待独立 Review 后受控执行。

### 第 8H 轮正式输出细分诊断与 node22 同源 artifact（2026-08-13）

本轮以干净提交 `cfa9668` 为基线，只使用独立 Review 提供的脱敏聚合事实：新一代内部群原生明确 @ 的
AG23 入站为 accepted/command_submitted，formal Job 在 attempt=1 以固定
`DIFY_FORMAL_OUTPUT_SHAPE_INVALID` 失败，Dify turn 为 failed 且没有 capability/intent/result binding，
final card 在 attempt=2 delivered；受控复测已无条件 rollback，全部临时 runtime 已清理。该事实证明飞书
链路通过，线上正式 Dify 业务分支的 `workflow_finished/output` 形状仍未通过；本开发轮不得读取 profile、
凭据、provider raw、消息正文或 ID，也不访问外部飞书/Dify。

静态审计确认第 8G 轮把 `DuplicateWorkflowFinished`、`WorkflowDataShape`、`WorkflowOutputsShape` 与
`FormalAnswerOutputShape` 合并为同一固定码；因此当前真实证据无法唯一确定失败点，禁止据此猜测或放宽
线上 Schema。本轮将前三类分别映射为 `DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE`、
`DIFY_FORMAL_WORKFLOW_DATA_INVALID` 与 `DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID`；
`FormalAnswerOutputShape` 继续使用
`DIFY_FORMAL_OUTPUT_SHAPE_INVALID`。四者均进入既有有限持久化白名单；details/reason/raw/异常文本仍不
进入 Job、turn、公开 evidence 或日志，其它协议失败仍使用 `DIFY_STREAM_INVALID`。

主 Review 同日对企业页面只读核验的事实为：目标 Chatflow 页面显示已发布 3 天，当前草稿自动保存；这不
证明已发布版本代码等于当前草稿。草稿 node22 的输入精确为 `body=20.body(string)`、
`public_answer=21.text(string)`、`turn_ref=02.turn_ref(string)`、`intent=02.intent(string)` 与
`status_code=20.status_code(number)`，唯一输出为 `result:string`，99B 绑定 `22.result`。页面已有 node22
草稿代码，但仓库此前没有同源可执行 artifact。

Round 8H 冻结并实现纯标准库 `task005c_business_output_wrapper.py`，函数签名与上述五变量精确一致，
唯一返回 `{"result":"<formal-chat-output.v1 JSON string>"}`。artifact 严格校验 HTTP 200、
`BusinessCapabilityResponse` 的精确字段、权威 turn/intent/capability/status/uiView、有限大小与私有 reasoning；
AG23 `score_overview` 的 `ok/insufficient/failed` 均可确定性封装，`resultRef/contextUpdates` 只能原样复制
工具响应。node21 `public_answer` 只做大小校验后整体丢弃，其中任何私有 reasoning 均不会进入输出；最终
wrapper 使用不含业务事实的固定占位正文；FastAPI 继续从已授权 PostgreSQL snapshot 重建公开业务正文。
额外字段、伪造 turn/result ref、私有 reasoning、
越界与非有限数值均 fail closed；不改变 Citation、授权、result binding、确定性评分或防二次 POST。

仓库目标蓝图显式升级为 `task005c-chatflow-blueprint.v4`，节点/边/Dataset 均不变，只新增 node22 同源
artifact、五输入 selector、唯一 `result` 输出和 99B selector。该 artifact 不负责修改或发布企业 Dify；
真实 AG23 领导演示仍必须 Job succeeded、授权 snapshot/边界说明与 final/delivered 全部通过。TASK 继续
保持 `in_progress`，不更新 `MASTER_PLAN.md`。

离线实施证据：确定性导出 `scripts/export_dify_formal_contracts.py` exit 0；受影响 Dify/formal/Feishu
evidence 与 artifact drift 定向共 189 passed；变更 Python 的 Ruff 通过；正式 `mypy .` 通过（204 source
files）；`git diff --check` 通过。测试使用工作区内独立 uv cache/basetemp，未加载任何 profile，未连接
PostgreSQL/飞书/Dify，也未读取 provider raw、消息正文、ID 或凭据。本轮尚未把 artifact 写回企业草稿，
更未发布；真实诊断细分码与 AG23 Job succeeded 仍待独立 Review 后受控复测。

### 第 8I 轮真实 AG23 成功证据、正式 Tool ingress 与领导卡片收口（2026-08-13）

独立 Review 完成受控真实重测并已回滚、清理全部临时进程与 tunnel 状态。仅记录以下脱敏权威事实：内部群
原生明确 @ 的消息为 accepted/command_submitted，chat=`group`、principal=`explicit_identity`；formal Job
attempt=1 `succeeded`、error=null；Dify turn `completed`，`sourceCapability=score_query`、
`queryIntent=score_overview`，result/provider binding 均完成。PostgreSQL 授权结果为
`base-tier-result.v1`、S1、`base_tier_only`、`synthetic=false`；CN5C 第 1/2 轮的
maximumDroppedFrames 均为 1、baseTierScore 均为 100、availability 均为 available，边界精确为
“基础档位，不含未具备变量的扣分项”。飞书单卡 final/delivered，initial reply 与一次 update_card 均
succeeded，绿卡正确展示两轮 100/100、事实依据、业务解读、建议和适用边界。测试后 message-evidence
profile 已 rollback，loopback ingress、临时 tunnel 进程与状态均已停止/移除；这些事实不包含任何真实
app/token/URL/trace/request/provider ID。

首次失败的根因是 Dify node20 临时 base URL 旧值残留并与新值发生拼接。修正方式是完整替换 base URL，
同时保留动态 `tool_path` 变量；不得记录真实 URL。更新草稿后必须确认只存在一个 scheme/authority、旧 host
不再出现、动态 tool path 只拼接一次，等待自动保存后重新发布。临时 URL 撤销后 ingress 恢复默认离线；
本开发轮不访问或修改企业 Dify/飞书页面。

Round 8I 冻结以下仓库契约：

- `dify_tool_ingress_formal` 仍默认关闭，只能由显式 formal profile 启动。启动后在只读 PostgreSQL 事务中核对
  固定 `imaging_business_test`、无掩码 IPv4 loopback 与 runtime role；随后要求恰好一个 active
  `tenant_s1_public` Feishu app binding，并复用共享 S1 authorization evaluator 重验 tenant/user/scope、
  时效 UserRole 与 active Role。零个/多个 binding、inactive/expired/non-S1/revoked、实际 DB/role 漂移均
  fail closed；环境中的 `LOCAL_MVP_TENANT_KEY/USER_KEY/SCOPE` 不得覆盖数据库派生目标。默认 profile 不读取
  DB 配置、不查询数据库；Windows Selector policy 必须在 app/runtime 构造前安装；
- 卡片主业务区不显示 UUID，也不以“结果编号”替代。对于已授权 `BaseTierResultV1`，repository 从同一
  PostgreSQL result snapshot 确定性生成“结果依据”，格式由主体、已批准结果类型和 available 轮次数组成，
  例如 `CN5C · AG23 基础档位 · 2 个有效轮次`；Dify/LLM 不参与生成，代码也不硬编码本次对象或轮数。
  无结果、全 unavailable、insufficient/failed 不伪造依据。完整 resultRef 与 Trace/Request 仍保持原绑定，
  仅移入低显著性的“技术追踪信息”供复制、审计和排障；结论、事实依据、限制边界始终优先展示；
- 本轮不改变评分规则、阈值、resultRef 持久化/绑定、幂等、Citation、防二次 POST、正式 Job 或 Dify 发布
  语义；TASK 继续 `in_progress`，不更新 MASTER_PLAN。

离线开发证据：受控目标、Tool ingress、卡片 projection/SDK renderer 与 Feishu artifact 初始定向 93 passed，
补充 ingress/target 组合回归 61 passed；最终 TASK-011A API/contracts/database 相关矩阵 568 passed、27 skipped、
592 deselected，skip 为未启用 TASK-003 PostgreSQL profile或当前平台 symlink 条件。全仓 Ruff exit 0；正式
`mypy .` exit 0，206 source files；Feishu contracts 确定性导出与 drift 3 passed；`git diff --check`
与变更文件 UTF-8/敏感模式扫描通过。本轮未加载 profile、未连接 PostgreSQL/飞书/Dify，也未启动 worker
或外部网络；真实成功事实来自独立 Review 已完成并回滚的上一受控执行，本提交只提供可重复仓库路径与展示收口。

Round 8I 独立 Review 修复轮审查 `ef89e9e` 后发现并关闭两项问题：P1 为卡片声明 JSON 2.0 却使用该版本
不支持的 `note` 组件；现已按飞书 JSON 2.0 普通文本契约改为唯一 `element_id=technical_tracking` 的
`div/plain_text`，并固定 `notation` 字号和 `grey` 字色，完整 resultRef/Trace/Request 仍仅位于低显著性技术
追踪区，主业务区不恢复 UUID，最终 30 KiB 门禁不变。P2 为 formal target resolver 在 transaction begin
失败时未进入清理边界，且 rollback/close 异常可能掩盖固定状态；现已覆盖 begin、SET/query/authorization、
rollback 与 close 全生命周期，清理均为 best effort，调用方只接收既有固定 `FEISHU_FORMAL_TARGET_*` 状态。
修复后变更文件定向 Ruff 与 26 项回归通过；全仓 Ruff exit 0，正式 `mypy .` exit 0（206 source files）；
全部 39 个 Feishu/Dify Python 测试文件 `798 passed, 47 skipped`，skip 仍仅来自未启用 TASK-003 PostgreSQL
profile 或当前平台 symlink 条件；Feishu contracts 确定性导出与 drift `15 passed`。本修复轮未加载任何
profile，未连接 PostgreSQL/飞书/Dify，也未启动 worker 或外部网络；`git diff --check`、变更文件严格
UTF-8/BOM 与新增行敏感模式扫描均通过，最终 P0-P3 自查无剩余；TASK 继续 `in_progress`。

### 第 8J 轮 Windows E2E 进程树回收与隧道证据边界（2026-08-13）

独立 Review 在 `ef89e9e` 与 `a9c91b3` 代码的受控复测中发现：多次 `run-message-e2e` 以
`INCONCLUSIVE` 返回或被 Ctrl+C 中断后，Windows 曾遗留三组 `run_feishu_worker.py` 与
`run_feishu_formal_dispatcher.py` 后代进程；精确人工停止后数量为零。根因是内层 supervisor 只对两个
`uv` 包装进程调用 `terminate/kill`，Windows 不保证其 Python 后代随包装进程退出；外层又只在异常路径调用
树级清理。Round 8J 冻结并实现：两个受控 runtime 与外层 inner 都由精确 owned tree 容器启动，内层在
PASS、INCONCLUSIVE、FAILED、异常与取消的所有出口有界回收完整子树，外层在正常返回和异常/Ctrl+C 后
执行最终兜底。Windows 在 gate 仍阻塞且尚不能 spawn `uv` 时，先把 gate 原子加入带
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的 Job Object，再放行固定命令；即使根包装随后先退出，父进程仍以
Job handle 终止后代并查询 `ActiveProcesses=0`。POSIX 则使用独立 session/process group，即使 group leader
先退出仍按原 PGID 终止并探测组消失。禁止按进程名枚举或终止无关进程；树级操作无法证明完成时固定失败。

独立 Review 对初始提交 `81a50c3` 发现 P1：旧 `_stop_process_tree()` 在根进程已经退出时直接返回成功，
Windows 最小复现证明后代仍可写出 marker；POSIX 也存在同类 leader-exit 竞态。最终修复不再用已退出根 PID
追溯 Windows 父子关系，生产启动统一使用上述 Job ownership；非 Job 的 Windows 根若已经退出只会 fail
closed。新增跨平台真实回归先让 owned root 退出并保留延迟后代，再证明后代被清理、独立无关进程继续存活。

同一轮受控复测还得到以下脱敏事实：私聊和内部群原生明确 @ 均已证明长连接 accepted、formal Command、
初始“正在检索”卡与最终失败卡可达；最新 Dify 调用在 0 秒失败，本地临时 tunnel verifier 同时通过。Job
按既有安全边界保持 `DIFY_DISPATCH_OUTCOME_UNKNOWN`、attempt=1，Dify turn 保持 `dispatching`，禁止
自动二次 POST；该事实不能冒充 Round 8I 新版最终绿卡已经再次由真实平台验证。复测结束后全部 worker、
dispatcher、8040 ingress、cloudflared 与 tunnel state 均已清零，message-evidence profile 已 rollback。

本地 tunnel verifier 只证明 operator 所在主机能够到达入口，不证明企业 Dify 执行节点能够到达同一入口，
也不能区分企业出口策略、DNS、隧道路由或上游在请求前后的具体失败点。现有
`DIFY_DISPATCH_OUTCOME_UNKNOWN` 已是当前证据可支持的最窄固定状态；在没有企业侧受控关联接收事实时新增
更细本地状态码会制造伪精度，因此本轮不猜测外部根因、不新增误导性诊断码。TASK 保持 `in_progress`，后续
真实复测仍需同时证明企业 Dify 到入口、formal 终态与新版 final card。

离线开发证据：`tests/api/test_feishu_live_e2e.py` 30 passed，覆盖正常、超时、异常、取消、外层 Ctrl+C、
owned root 先退出、无关进程隔离与两层 supervisor 的 nested Job 树级清理，并在当前 Windows 上证明 owned
Python 后代被终止而独立无关进程继续运行。最终 Ruff、mypy、
相关测试与 diff/sensitive scan 均通过：全仓 Ruff exit 0，正式 `mypy .` exit 0（208 source files），默认
离线全量 `1184 passed, 99 skipped`，skip 仅来自未启用 TASK-003 PostgreSQL profile与当前平台 symlink 条件；
`git diff --check`、变更文件严格 UTF-8/BOM 与新增行凭据/真实标识/个人路径扫描均通过。本开发轮未加载任何
profile、未连接 PostgreSQL、飞书或 Dify，也未启动真实 supervisor 或外部网络。

### 第 8K 轮真实业务闭环、停止探测修复与验收审计（2026-08-13）

提交 `ea1b7b9` 已通过独立 Review，P0/P1/P2/P3 均无 finding；进程树定向由 Review 独立复跑
30 passed。其后的新一轮受控验证只记录以下脱敏事实：

- 新临时 Tool ingress 从数据库唯一 active public-S1 映射派生启动，并通过本机 tunnel boundary verifier；
  企业 Dify node20 草稿在“一个新 scheme/authority + 动态 `tool_path` 恰好一次”的防拼接校验后自动保存并
  发布。本轮自然语言业务调用成功，因而企业 Dify 执行节点到该临时入口的路径已由实际请求证明；
- 内部群原生明确 `@机器人` 的自然语言 AG23 请求被 accepted，先显示“正在检索”，随后同一张卡片更新为
  绿色成功结果。权威 PostgreSQL 结果为 CN5C、AG23 基础档位、两个有效轮次，两轮均为 100/100；边界仍是
  “基础档位，不含未具备变量的扣分项”；
- 新版主业务区确定性显示“结果依据：CN5C · AG23 基础档位 · 2 个有效轮次”。完整 ResultRef、Trace、
  Request 只保留在低显著性的技术追踪区；业务结论、事实依据与边界优先，结果绑定和审计语义未改变；
- 结束后 message profile rollback 成功；本机 8040 listener、cloudflared、worker、dispatcher 与 supervisor
  计数均为 0，live tunnel state 不存在。立即执行的 stopped 探测仍收到 Cloudflare 边缘 HTTP 响应，因此
  不能声称临时公网 URL 已不可达；可证明的结论仅是本地 origin、进程和业务服务均已关闭；
- 本环境 PTY 的 Ctrl+C 没有转发给 supervisor。Review 使用已精确确认的 supervisor 根 PID 执行
  `taskkill /T /F`，并验证整棵树零残留；该现场证据是应急回收，不冒充 `ea1b7b9` 正常 `finally`/Ctrl+C
  路径已被真实验证。后者由独立通过的 owned-tree 离线回归证明。

上述 stopped 探测暴露一项新的 P1：旧 `verify_stopped` 把任何 HTTP 响应都判为仍可达，无法识别 quick
tunnel 已撤销但 Cloudflare edge 仍返回标准无 origin 失败页的情形。最窄修复只新增以下成功分支：状态码
精确为 530、`Server` 精确为 `cloudflare`、`Cache-Control` 含独立 `no-store` 指令且媒体类型精确为
`text/html`；实现使用 streaming response，只读取状态码与响应头，不读取或记录 body、URL 或 token。
既有 timeout/`NetworkError` 仍表示当次不可达并保持成功；401、其它状态，以及缺失/伪造任一必要元数据的
530 均继续 fail closed 为 `REVOKED_TUNNEL_STILL_REACHABLE`。

#### A1-A14 最终证据审计

| ID | 结论 | 证据摘要 |
|---|---|---|
| A1 | 满足 | 官方 SDK v2 事件、严格 typed-object normalization、3 秒预算、固定 retry 与非法事件矩阵均有离线回归；真实长连接已接收单聊与群聊事件，未实现 webhook 验签解密 |
| A2 | 满足 | migration `0010`、权威授权 evaluator 与真实 PostgreSQL 门禁覆盖显式身份和 public-S1；真实群消息记录 explicit identity，Tool ingress 从唯一 public-S1 映射派生；跨租户/bot/外部群等均 fail closed |
| A3 | 满足 | 真实消息创建既有 Conversation/Command/Job，Dify turn 与授权 result binding 完成；没有第二套飞书评分或会话事实 |
| A4 | 满足 | `event_id/message_id` 数据库唯一约束、并发/重启重放、稳定 card UUID 与 initial/update 单卡回归证明同一消息不重复 Command/结果/首卡 |
| A5 | 满足 | 重连、乱序、超时、平台/仓储失败、有限重试、outcome-unknown fence 与 owned-tree 全出口回收均有回归；Review 独立进程树定向 30 passed，真实卡片从处理中单调更新到 final |
| A6 | 满足 | projector 只消费 PostgreSQL public events；真实卡片先显示“正在检索”再同卡更新，未展示 Prompt、CoT 或 provider raw |
| A7 | 满足 | 真实 final card 从授权 `base-tier-result.v1` snapshot 重建 CN5C 两轮 100/100、自然语言结果依据和精确 limitation；内部标识仅留技术追踪区 |
| A8 | 满足 | ingress、拒绝、principal source、Command、delivery attempt、失败 fence 与 rollback 均有脱敏 PostgreSQL 审计；ResultRef/Trace/Request 保持绑定但不进入主业务区 |
| A9 | 满足 | 42 项 runtime grant、最小飞书权限、受控 profile/DACL/环境清洗与默认零网络测试均已验证；仓库和证据不保存凭据 |
| A10 | 满足 | 真实 message profile rollback、listener/runtime/state 清零；严格 530/no-origin 元数据与网络不可达均可证明 stopped，401/其它响应继续拒绝；事实保留且 Web/formal 与通道生命周期隔离 |
| A11 | 满足 | `ea1b7b9` 前后全仓 Ruff、mypy 208 source files、默认离线 1184 passed/99 skipped、真实 PostgreSQL/migration、前端 contracts/lint/57 tests/build 与独立进程树 30 tests 均已有记录 |
| A12 | 满足 | 真实私聊知识问答与内部群 AG23 均形成“提问→处理中→最终结果”；本轮绿色 AG23 卡展示结论、事实依据、边界及低显著性技术追踪 |
| A13 | 满足 | 真实单聊和内部群原生明确 @ 均 accepted；未 @、bot/app sender、外部群和跨租户拒绝矩阵由领域、adapter 与 PostgreSQL 回归覆盖 |
| A14 | 满足 | 真实 AG23 唯一授权结果成功；零/多候选澄清与伪造 UUID 不绑定/不驱动评分由 deterministic contract/repository 回归覆盖 |

Round 8K 开发验证结果：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run --no-sync pytest -p no:cacheprovider --basetemp .codex-tmp-r8k-tunnel-final tests/scripts/test_ephemeral_dify_tunnel_verifier.py tests/scripts/test_ephemeral_dify_tunnel.py -q` | 0 | 33 passed；覆盖严格 530 元数据组合、401/其它响应/不完整或伪造 530 fail closed、timeout 与 NetworkError 保持 stopped success，且 530 response body 不被读取 |
| `uv run --no-sync pytest -p no:cacheprovider --basetemp .codex-tmp-r8k-related tests/scripts/test_ephemeral_dify_tunnel_verifier.py tests/scripts/test_ephemeral_dify_tunnel.py tests/api/test_feishu_live_e2e.py -q -k "not test_windows_tree_cleanup_kills_only_the_owned_descendants"` | 0 | 62 passed，1 deselected；本轮 verifier、tunnel 与 live supervisor 其余相关回归通过 |
| `uv run --no-sync ruff check --no-cache .` | 0 | 全仓通过；仅报告 4 个既有、Git-ignored 且当前 ACL 不可读临时目录的发现警告 |
| `uv run --no-sync mypy .` | 0 | 208 个源文件无问题 |
| `git diff --check`；7 个变更文件严格 UTF-8/BOM 检查；新增行敏感模式扫描 | 0 | diff 无空白错误；UTF-8 全部有效且无 BOM；271 行新增内容未命中凭据赋值、DSN、私钥、真实 UUID 或个人绝对路径模式 |

上述 related 首次未排除的运行只有既有 Windows raw `taskkill` 集成用例失败：当前受限开发进程对自行创建的
测试进程调用 `taskkill` 也返回非零；这不是本轮 530 逻辑回归，且没有据此声称进程树门禁通过。该门禁仍以
`ea1b7b9` 独立 Review 在授权 host 上实际复跑的 30 passed，以及本轮最终 Review 两个相关文件合计
57 passed 为证据；受限开发进程的差异没有被隐藏或冒充为通过。

最终独立 Review 已完成：审查范围为 `ea1b7b9..f6fc236`，P0/P1/P2/P3 均为 0；`git diff --check`
通过，`tests/scripts/test_ephemeral_dify_tunnel_verifier.py` 与 `tests/api/test_feishu_live_e2e.py` 合计
57 passed，全仓 Ruff 通过，正式 `mypy .` 为 208 个源文件通过。Review 还对当前 revoked state 执行
`--expect-stopped` 真实命令并通过，输出未包含 URL 或 token；复验结束后工作树 clean。

A1-A14 的产品与工程证据均已满足，最终独立 Review 也已关闭全部 finding，TASK 状态因此标记为 `done`。
本结论不把 PTY 未转发的 Ctrl+C 现场写成正常 `finally` 真实验证，也不把 Cloudflare edge 的 530 响应写成
公网 URL 已不可达；TASK-011B 可继续单独归档，但不再阻塞 TASK-011A。下一项 TASK-006 仅进入待规划状态，
本轮不启动其实施。

## 回滚

停用飞书受控 profile 和长连接消费入口，保留 PostgreSQL 事实与审计；必要时关闭飞书投影但保留 formal API。不得删除事件、重写评分规则或以人工消息冒充业务结果。

## 开发对话实施提示词

```text
你是 TASK-011A 的开发实施角色。开始前完整读取 AGENTS.md、
docs/plans/CODEX_TRANSITION_ADDENDUM.md、docs/plans/MASTER_PLAN.md、
docs/plans/DECISION_LOG.md、docs/adr/ADR-0010-feishu-mvp-channel-boundary.md
和 docs/tasks/TASK-011A.md。只在独立 codex/task-011a-feishu-mvp 分支实施本契约，
不得读取、索要或提交真实飞书/Dify/数据库凭据，开发完成前不访问飞书管理页，不修改评分公式。

先冻结事件/卡片/审计契约，再实现 Fake/离线官方 SDK 长连接事件、服务端身份映射、
message_id 幂等、formal Conversation/Command 复用、PostgreSQL 公开事件投影、
单聊与内部群聊 @、AG23 唯一运行绑定、处理中卡片、最终结果卡片、有限重试和停用回滚。
长连接回调必须在 3 秒预算内只完成持久化接收/幂等登记，耗时业务异步执行。默认测试必须零飞书网络；真实 smoke
只能由显式受控 profile 执行。不得让飞书 payload 决定 tenant、权限、resultRef 或分数，
不得展示 Prompt、思维链、原始 Provider 响应或受限资料正文。

同步代码、Schema、migration、测试和文档，运行验收矩阵全部门禁并记录命令、退出码和
未执行原因。完成后只提交精确 diff，创建 Draft MR，交给独立 Review；不得自行合并、
发布飞书应用或把任务标记 done。最小权限仅申请单聊消息读取、群内 @ 消息读取、
以应用身份发送消息和 im.message.receive_v1 事件；不得申请群聊全部消息权限。
```

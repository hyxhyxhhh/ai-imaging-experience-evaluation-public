# TASK-005C 正式 Dify Chatflow 编排接入与端到端闭环

状态：done

- 实施分支：`codex/task-005c`
- 起点：`ed5ff32`
- 日期：2026-08-10
- 关联决策：DEC-008、DEC-010、DEC-012、DEC-013、ADR-0003、ADR-0007、ADR-0008、ADR-0009

## 独立 Review remediation（2026-08-10）

状态继续保持 `review`，仅关闭以下 findings，不扩展 TASK-005C 范围：

1. P1：`run_status → context_read` 当前视图矩阵不可达，必须形成真实 PostgreSQL-backed、当前 turn 绑定的 `run_status` 结果。
2. P1：formal Chatflow 完成允许缺少 Provider task ID；正式路径与数据库完成态必须强制非空且不可漂移，legacy 兼容路径不变。
3. P1：Windows clean checkout 的受控 JSON artifact 行尾不稳定；为正式 artifacts 冻结 LF 并在 detached clean worktree 复验。
4. P2：`.product-lockup span` 覆盖 `.product-mark` 的 grid 布局，需恢复桌面、移动与折叠侧栏的 IE 标识严格居中。
5. P2：缺少临时隧道安全验收器；新增只读、脱敏、无副作用 verifier，验证进程/目标/七路由/拒绝面/错误 token/停止失效。

remediation 不修改或发布真实 Dify，不启动真实公网隧道，不读取或输出凭据。

### Remediation 实施与复验证据

- `run_status` 现由 PostgreSQL 权威 `context_read` 结果生成，绑定当前 `turnRef`、active run、owner、tenant、scope 与 classification；Dify 不能伪造或改写运行状态。
- formal Chatflow 完成态同时在契约、service、repository、migration `0006_task005c_run_status_task` 和数据库约束中要求非空 Provider task ID；legacy 路径保持原兼容边界。
- 正式 JSON artifacts、正式 OpenAPI 与前端 OpenAPI 均固定 LF。首次 detached Windows 复验发现 `scripts/export_openapi.py` 的文本模式写入仍会生成 CRLF，随后改为原始 UTF-8 bytes 并增加回归；最终 clean checkout 重生成 44 个文件，Git blob mismatch 0、含 CR 文件 0。
- Web 的 IE 标识恢复独立 grid，不再被通用 descendant span 规则覆盖；桌面和移动 golden 经人工核对更新，强制自启动 Playwright 覆盖桌面、平板、移动、API 重启与代理边界并通过 8/8。
- 新增只读隧道验收器，只消费脱敏 state/进程信息并验证目标为 `127.0.0.1:8040`、七项 POST 路由、拒绝面、错误 token 和停止失效；本轮没有启动真实公网隧道。

最终门禁结果：

| 命令/验证 | 结果 |
| --- | --- |
| `uv sync --frozen`、`uv run ruff check .` | 退出码 0；43 packages，Ruff 通过 |
| `uv run pytest -q` | 退出码 0；487 passed、72 PostgreSQL skipped |
| `uv run --env-file .env.task003.local pytest -q` | 退出码 0；559/559 |
| remediation 定向契约/adapter/verifier | 退出码 0；59/59 |
| 真实 PostgreSQL turn/scoring ingress 定向 | 退出码 0；20/20 |
| `uv run mypy apps src tests scripts` | 退出码 0；122 source files |
| migration `0006 → 0005 → 0006`、`alembic current/check` | 退出码 0；current 为 `0006_task005c_run_status_task (head)`，无漂移 |
| 前端 frozen install、contracts、lint、Vitest、build | 退出码 0；43/43；最大首屏 chunk 430.14 kB、gzip 140.39 kB |
| 强制自启动 Playwright | 退出码 0；8/8 |
| detached Windows clean checkout artifacts | 44/44 逐字节一致；blob mismatch 0；CR 文件 0 |

文档与安全复验：38 个跟踪 Markdown 均可读取且未闭合围栏为 0；禁止跟踪的 env 文件、变更新增个人绝对路径、私钥、有效凭据形态和前端 `dist` 敏感文件命中均为 0；`git diff --check` 通过。既有未跟踪 `.codex-imported/` 保持原状。

本轮实现提交为 `c5c296e`，跨平台 OpenAPI 写入修复为 `227e073`。clean checkout 首次复验还发现两项评分源测试无条件依赖 Git 忽略的已审批工作簿；`6c66750` 将“未配置受控源”准确标记为 skip，而在源已配置时继续执行严格哈希与单元格校验。最终 detached Windows worktree 的纯 clean 默认全量为 485 passed、74 skipped；临时配置同一受控源（SHA-256 一致且不进入 Git）后的真实 PostgreSQL 全量为 559/559；知识参考、正式 contracts/OpenAPI/Dify artifacts 定向为 53/53，全部受控文件均为 `i/lf w/lf attr/text eol=lf`。临时 worktree 与受控源副本已一并移除。

TASK-005C 继续保持 `review`，等待独立复审；企业草稿发布、真实临时 HTTPS 和 Service API smoke 仍未执行，不能据此宣称外部闭环通过。

### 独立复审第二轮 remediation（2026-08-10）

新增 2 个 P1、1 个 P2 已修复，任务继续保持 `review`：

- P1 `run_status`：MVP 不再接受模型生成的 explicit UUID。02 节点只接受受控 `pageContext.activeRunRef`，缺失即澄清；FastAPI capability 再从当前 command 的 PostgreSQL payload 重读并精确匹配该引用。随机伪 UUID和由当前 command/turn 推导的 UUID 均有独立对抗测试。
- P1 migration：0006 为合法 0005 completed/task-null 历史行增加显式 `provider_task_id_missing_legacy` 审计位，不生成或回填虚假 Provider ID。新 turn 无法设置该位；新 completed 仍必须具有真实 task ID。真实 PostgreSQL 已验证 `0005 历史行 → 0006 保留 NULL+审计标记 → downgrade 恢复 0005 → 再 upgrade`。
- P2 tunnel verifier：拒绝路径现在同时发送 GET 与带错误 Bearer 的 POST，二者都必须返回 404；“工具 POST 401、拒绝路径 GET 404、拒绝路径 POST 401”的错误代理会失败关闭。

第二轮复验证据：Ruff、mypy 122 files 通过；契约与 verifier 定向 44/44；真实 PostgreSQL 三项定向 3/3；默认全量 490 passed、73 skipped；显式 PostgreSQL 全量 563/563；migration `0006→0005→0006` 与 `alembic current/check` 通过且无漂移；前端 contracts/lint、Vitest 43/43、build 通过。未修改 Web UI，因此沿用本轮前已通过的强制自启动 Playwright 8/8，不重复更新 golden。

### 真实联调 Windows runtime remediation（2026-08-10）

真实工具入口启动暴露出 Windows 专属事件循环问题：Uvicorn 默认 `auto` 在 Windows 选择 ProactorEventLoop，而 psycopg async 需要 SelectorEventLoop，导致 scoring/formal ingress 启动阶段的 principal 解析失败并被稳定脱敏为 RepositoryError。仓库未因此放宽错误脱敏或数据库门禁。

`scripts/run_dify_tool_ingress.py` 现与已验证的 local MVP launcher 对齐：仅在 `sys.platform == "win32"` 时设置 `WindowsSelectorEventLoopPolicy`，并始终以 `uvicorn loop="none"` 尊重显式 policy；非 Windows 不修改事件循环策略。未配置/错误 profile 仍在创建 Server 前失败关闭，默认零网络和零数据库行为不变。

复验证据：入口测试 46/46；API 与 scripts 回归 218/218；Ruff 通过；`uv run mypy apps src tests scripts` 通过 122 个 source files。测试分别模拟 Windows 与非 Windows，断言 Windows policy 调用次数和传给 Uvicorn 的 `loop="none"`；本开发线程未访问 Dify、未启动公网隧道、未读取本机 env 内容。TASK-005C 继续保持 `review`。

### 公开分析体验与丰富业务回答 remediation（2026-08-10）

- 企业 Dify 草稿的知识解释与业务事实解释节点已改为面向业务的五段式回答：结论、事实依据、业务解读、建议、适用边界。知识事实仍只来自唯一 Dataset，评分数字仍只来自 PostgreSQL snapshot。
- Deepseek-v4-flash 在 QueryPlan 前输出的 `<think>...</think>` 只允许在 `02` 节点入口作为前置私有块被立即丢弃；缺少闭合标签或在 JSON 后混入私有块时失败关闭。私有推理不进入服务端消息、事件、日志或 Web。
- formal API 新增四阶段公开进度：理解问题、检索审批资料/查询评分事实、校验权威结果、组织回答。阶段来自持久事件，不伪造模型思维过程。
- Web 在同一助手消息卡中展示阶段进度；成功后原卡片收起进度并平滑展开最终回答。暂停、超时和失败保留已完成阶段及恢复/重试操作，`prefers-reduced-motion` 下关闭延迟和位移动画。
- 完成后可展开“分析摘要与处理依据”，其内容只由 intent、capability、Citation/Evidence 数量、PostgreSQL resultRef 和校验状态确定性生成，不包含 chain-of-thought、agent_thought、Prompt 或 Provider raw。

首轮独立 Review 发现阶段事件末尾批量提交和 failed/dead 无可执行重试。remediation 后四阶段分别在 Gateway 前、Gateway 输出到达后、权威校验后和助手消息持久化前独立提交；未验证阶段只携带 pending 状态，只有 composing 可携带已验证 provenance。failed/dead 现在把当前阶段标为失败并保留原用户问题，“重新处理”使用新幂等键创建新命令；cancelled 显示已停止。刷新后仍可从持久事件和原始用户消息恢复该操作。

最终复验证据：Ruff 通过；mypy 123 source files；真实 PostgreSQL 全量 581/581；前端 Vitest 57/57、contracts/lint/build 通过；强制自启动 Playwright 更新受控 golden 与普通回归均为 8/8。浏览器截图人工核验了处理卡、回答展开、分析摘要、桌面/平板/移动端和无横向溢出。

### 企业发布与真实端到端验收（2026-08-10）

- 主 Review 对话在企业页面完成 14 节点 Chatflow 发布，模型为 Deepseek-v4-flash，唯一知识源为部门已批准 Dataset；发布页面显示最新版本已生效。
- 启动只转发 `127.0.0.1:8040` 的临时 HTTPS 隧道后，独立 verifier 通过七项白名单 POST、错误 token、拒绝路由及本机目标核验；未把 URL 或 token 写入仓库和验收输出。
- 第一次真实知识问答在原 15 秒 Gateway 上限处进入可恢复失败；丰富业务回答实际耗时约 24 秒。默认 Gateway 上限有界调整为 45 秒；独立复审随后发现它超过原 30 秒 Worker lease，已把正式 lease 调整为 55 秒，并由构造门禁强制 lease 至少比 Gateway timeout 多 5 秒且仍低于 Web 60 秒监控窗口。刷新后的“重新处理”使用新幂等键成功完成。
- 真实知识问答通过完整链路：Dify Service API、唯一 Dataset、Citation、formal API、PostgreSQL 消息/事件和 Web。页面在同一助手卡中先显示四阶段进度，随后平滑展开“结论、事实依据、业务解读、建议、适用边界”，并展示正式知识依据与确定性分析摘要；未出现 `<think>`、agent thought 或 Provider raw。
- 第一次真实评分请求因临时 quick tunnel 失联而失败，系统没有保存伪助手答案并提供可执行重试。重建隧道后又发现 HTTP 节点把根路径与完整 `tool_path` 重复拼接；修正为“HTTPS 主机 + 白名单完整路径”、重新发布后通过。
- 最终真实评分闭环已通过：用户自然语言询问 CN5C 基础档位，Dify 一次语义解析后调用 `score_query`，FastAPI/PostgreSQL 返回两轮最大丢帧数 1、AG23.v1 基础档位 100/100；Dify 只生成业务解释，formal API 二次校验并持久化，Web 同卡片展示权威结果、计算边界和来源入口。正文明确该结果不代表完整 KEI、KEP 或最终评分。
- 浏览器验收期间工具 Bearer 曾进入受控浏览器调试输出；旧值已立即轮换，本机入口与 Dify HTTP 节点均改用新值并重新发布，仓库、日志和验收文档未保存凭据。随后因企业网络下 quick tunnel 的 QUIC 连接出现空闲断连，启动器固定使用 HTTP/2；七工具白名单 verifier 再次通过。最终以“请评估 CN5C 的基础档位，并说明计算边界”重新验收，页面无失败提示，展示 100/100、丰富业务解释、确定性分析摘要及四阶段同卡进度，未出现私有推理内容。
- Windows 停止脚本改为在严格校验进程身份后强制结束进程树，并在日志仍被占用时保留 state 供安全重试，避免出现“状态已删但隧道仍运行”的失配。
- 最终独立只读复审范围为 `c1457ac..aa067f0`，未发现 P0-P3 finding；复跑 offline/tunnel 29/29、真实 PostgreSQL formal API 28/28、Ruff、mypy 和 `git diff --check` 均通过。由此关闭上一轮 Gateway timeout/Worker lease P1，并将 TASK-005C 更新为 `done`。

真实失败与恢复均保留在 PostgreSQL Job 和公开阶段事件中；验收期间没有把密钥、隧道 URL、Dataset 正文或模型私有推理写入 Git、前端构建或任务证据。临时隧道仅用于受控 MVP 验收，不替代企业内网长期入口。

## 背景与目标

TASK-005A 已建立默认关闭、仅监听 `127.0.0.1`、只暴露七项 POST 的 Dify 工具入口；TASK-005B 已将其中五项接到 PostgreSQL 权威评分事实，并把唯一可执行计算限制为 AG23 基础档位。本任务把企业 Dify Chatflow 作为正式自然语言编排中心，准备企业可达的最小 HTTPS 工具桥，并把 Dify、PostgreSQL formal API 与正式 Web 串成可恢复、可追溯的闭环。

## 分工

本开发对话负责仓库侧契约、formal Dify adapter/dispatcher、必要的 PostgreSQL 关联、七工具 ingress/启动与撤销脚本、正式 Web、自动化测试，以及可直接照录到 Dify 的节点蓝图与验收清单。本开发对话只读核验企业页面，不执行页面修改、保存、发布或 App Key 轮换。

主 Review/规划对话负责企业 Dify 页面实际编排、发布、回滚点核验和凭据轮换。仓库侧完成后，本任务先进入 `review`；主对话回传发布事实后，再执行最终真实接线与 smoke。页面访问在本线程不可用不阻塞仓库侧准备。

## 已确认资产与业务事实

- 企业管理域：`https://dify.example.com`；Service API：`https://dify-service.example.com/v1`。
- Chatflow App UUID：`1f989325-e591-4611-b5e6-0d9091067046`；readiness 必须确认 `/info.mode=advanced-chat`。
- 唯一 Dataset ID：`afdc4fa9-818c-44d2-a481-f0ec9ed05442`；资料已经部门审批，正式产品语义为 `department_approved`。
- 结构化准备度、召回质量和冲突是独立状态；不得把已审批资料称为测试、演示、未验证或未清洗测试知识。
- 模型使用企业页面实际提供的 Deepseek-v4-flash，以主对话发布页面显示的准确模型标识为准。
- 轮换后的 Service API Key 与独立工具 token 只从 Git 忽略的本机配置进入服务端进程；旧泄露 Key 禁止使用。
- 唯一可执行评分仍为 ADR-0008 的 AG23 基础档位；AI23 只登记、不执行。

## 冻结架构

```text
页面受控上下文 + 用户自然语言
  -> Dify 一次 query-plan.v1 语义解析
  -> Dify 内确定性 Schema/枚举/缺参校验与条件分支
  -> 唯一 Dataset 检索或七项 FastAPI 工具
  -> PostgreSQL 权威事实与确定性评分
  -> Dify 只解释工具事实
  -> 直接回复输出 formal-chat-output.v1 JSON 字符串
  -> workflow_finished.data.outputs.answer
  -> formal API 二次校验、关联、持久化
  -> Web 从 PostgreSQL 类型化结果渲染
```

Dify/LLM 只负责自然语言理解、澄清、路由、知识检索和解释；FastAPI/PostgreSQL 负责权限、业务事实、确定性评分、Evidence、resultRef 与审计。正式 profile 不在 Dify 前运行 ModelGateway 或本地关键词分类。Dify 自由文本不能创建或覆盖分数、Evidence、规则版本、resultRef、审批状态或报告事实。

## 仓库侧范围

1. 新增显式正式 profile，复用 Dify streaming、Provider conversation/message ID、引用两级获取和限长边界，把 formal dispatcher 切换为 Dify 中心化编排。
2. 为本地 Conversation/Job/turn、Provider conversation/message/task 和业务 resultRef 建立可审计关联；必要时只新增 revision `0005`，不改写 0001—0004。
3. 严格解析 `workflow_finished.data.outputs.answer` 的单个 `formal-chat-output.v1` JSON 字符串，校验其中 `assistantPayload` 与当前 turn、intent/capability/resultRef、owner/tenant/scope/classification 和 Citation Dataset；非法输出不得保存助手消息。
4. 对业务结果，助手正文和 Web 卡片只能由 PostgreSQL snapshot 生成；知识问答必须有唯一 Dataset 的可定位 Citation 才能声明资料支持。
5. 形成企业 Dify 节点、变量、JSON Schema、条件表达式、HTTP 工具和至少 28 条金标的可执行蓝图，不含 URL/token/知识正文。
6. 使用官方 `cloudflared` 临时、可撤销隧道方案，只转发 `127.0.0.1:8040`；提供安全启动、停止、失效与验证脚本，不在本线程启动真实公网隧道。
7. formal Web 显示部门已批准、评分事实已就绪、AI 服务状态，并分别呈现 Citation 与评分 Evidence；覆盖知识、基础档位、对比、解释、质量和澄清。
8. 完成默认离线、真实 PostgreSQL、OpenAPI/TypeScript、Web 和强制自启动 Playwright 回归。

## 主 Review/规划对话范围

- 保存 Dify 当前发布版本/DSL/节点/连线/模型/功能开关回滚基线。
- 在企业页面按蓝图编排、预览、运行金标并发布。
- 配置实际 HTTPS 工具 URL 和独立 Bearer，轮换/配置 App Key。
- 回传脱敏的发布版本、输入变量、输出字段、功能开关和 smoke 事实。

## 非范围

- 不执行 AI23，不新增未批准公式、权重、阈值、完整 KEI/KEP、总分或最终评分。
- 不实现工作簿其它规则、报告批准/发布、TranAI、正式 TestRun 全域、Redis 或公网部署。
- 不让 Dify Code/LLM 复制公式或计算正式分数，不从 Markdown 解析业务事实。
- 不把 basic_qa/dify_test/Fake 兼容路径暴露为领导演示产品语义。
- 不提交 Dify DSL 敏感副本、隧道 URL、token、Key、Provider 原始正文、Dataset 原文、数据库认证 URL、个人路径或敏感截图/trace。
- 不修改 `knowledge_research/` 或任务开始前已有 `.codex-imported/`、`artifacts/`。

## Dify 蓝图输出契约

发布草稿采用已在企业页面第二次覆盖导入并核验的 14 节点、13 条边：`00_开始→01_问题理解→02_契约校验与路由准备→03_意图路由`；知识分支 `10_正式知识检索→11_知识解释→12_知识输出封装→99A_知识回答`；业务分支 `20_业务能力调用→21_业务事实解释→22_业务输出封装→99B_业务回答`；澄清分支 `80_受控澄清→99C_澄清回答`。没有独立 envelope/知识证据条件/变量聚合/End 节点；三个互斥出口均形成同一 `outputs.answer` wrapper。

意图覆盖 `general_qa`、`score_overview`、`comparison`、`score_explain`、`data_quality`、`clarification_required`，并将 `run_analyze`、`report_draft` 降级为 `insufficient`。知识引用只来自 `retriever_resources`；工具 `evidenceRefs` 永不转换为 Citation。三个 Direct Reply 均输出 `formal-chat-output.v1`，其中 `assistantPayload` 必须使用确定性代码从服务端 envelope 提取的 `turnRef`；LLM 的 QueryPlan 不含该字段。

## HTTPS 与凭据边界

- 企业既有 HTTPS 优先；MVP 兜底为官方 `cloudflared` quick tunnel，目标固定 `http://127.0.0.1:8040`。
- 隧道不得转发 8000/5173/PostgreSQL，不暴露 docs、OpenAPI、health、会话、消息或静态文件。
- 工具使用独立 `DIFY_TOOL_API_TOKEN`，不得等于 Dify App Key 或 Web Bearer。
- 隧道 URL、PID、访问日志和凭据只进入被忽略的本机验收目录；停止隧道与入口即撤销。
- 正式 profile 默认关闭；默认/空配置继续零凭据、零数据库、零真实网络。

## 当前页面核验事实

2026-08-10 主 Review 对话通过用户桌面 Edge 核验目标 Chatflow：原发布图为“开始→知识检索→LLM 2（Deepseek-v4-flash）→直接回复”，Start 仅有 `sys.*` 变量且未显示自定义输入入口；已导出受控回滚 DSL（只记录 SHA-256，不提交路径或正文）。企业真实 streaming 探针确认 `workflow_finished.data.outputs` 仅有字符串字段 `answer`，事件包含 workflow/node/message/message_end；本线程据此冻结 Direct Reply JSON wrapper，但不修改或发布页面。

主 Review 对话随后通过“当前应用卡片 → 导入 DSL”覆盖草稿，仍未发布。修正系统变量模板后 14 节点图可完整执行；`turn-preview-knowledge-005` 返回完整九字段 `query-plan.v1`、`general_qa`、`missingFields=[]`、status `ok` 和两条目标 Dataset 引用。Deepseek-v4-flash 曾偶发漏掉 QueryPlan 顶层字段，因此正式 Schema 与提示词均要求九个顶层字段和完整 `scope/filters/presentation`，缺省值也必须显式输出。当前工具 URL/token 仍为 placeholder；AG23 规则查询当前召回为空，发布前稳定知识 smoke 采用 KEP/KEI 定义类问题。

第二次覆盖导入的草稿于企业页面自动保存，仍未发布。确定性 02 节点会覆盖模型伪造的缺参：comparison 原文含“全部机型/所有机型/全部对象/所有对象”时强制清空 `missingFields`；data_quality 原文含“这批/全部数据/所有数据/整体数据/当前数据”时同理。实页预览 `turn-preview-comparison-all-002` 与 `turn-preview-quality-batch-003` 均已进入 `20_业务能力调用`，仅因 placeholder `example.invalid` 在 DNS 阶段失败；`turn-preview-knowledge-008` 返回严格 wrapper、`general_qa/ok/text/resultRef=null` 和两条目标 Dataset 引用。可执行校验器与非敏感图 golden 已冻结在 `docs/dify/`。

## 数据、状态与 migration 影响

- 任务起点 PostgreSQL head 为 `0004_task005b_scoring_hardening`；实现新增不可变 revision `0005_task005c_dify_turn_binding`，remediation 只追加 `0006_task005c_run_status_task`，不改写已应用历史。
- 新表仅持久化本地 turn、Provider ID 与确定性 resultRef 关联，不保存 Provider 原始输出、prompt 或知识正文。
- 用户消息、Job、accepted event 第一事务提交；Dify/工具调用在事务外；Provider 输出与结果绑定通过后，第二事务保存助手消息、终态事件和 Job。
- Provider 失败保留可追踪失败状态，不保存伪助手答案；POST `/chat-messages` 不重试。

## 验收条件

- [x] 正式 profile 不调用 `ModelGateway.extract_intent` 或本地关键词分类。
- [x] Dify 蓝图包含实际字段、Schema、条件、工具请求/响应、回滚与至少 28 条验收用例。
- [x] Provider/local Conversation/turn/resultRef/Evidence 可追溯；跨会话、旧轮次、错 intent/capability/scope/classification 失败关闭。
- [x] General QA 只有受控 Citation 时才声明正式知识依据；无命中为 insufficient，实质冲突为 conflict。
- [x] 五项 PostgreSQL-backed capability 返回权威结果；`run_analyze/report_facts` 为 `insufficient`。
- [x] CN5C、四机型对比、解释和质量与 ADR-0008 一致；AI23 不执行。
- [x] formal Web 无 Fake/Demo/test/synthetic/unverified/未清洗测试产品文案，Citation 与 Evidence 分区展示。
- [x] 默认离线、真实 PostgreSQL、migration、OpenAPI/TS、Vitest、build、强制自启动 Playwright 和安全扫描通过。
- [x] 主对话发布前，本线程不把真实 Dify smoke 标记为通过；发布、真实闭环与最终独立复审完成后，任务状态更新为 `done`。

## 必测用例

- query-plan 版本、枚举、大小、未知字段、缺参与 intent/capability 分支；同一问题只解析一次。
- formal Dify 原始 QueryPlan 必须显式包含九个顶层字段及完整嵌套结构；共享 `query-plan.v1` 接收模型保留历史默认兼容性。02 节点按服务端原始问题确定性归一化全量 comparison/批量 data_quality，不能信任模型的 subject 缺参判断。
- assistant payload 缺失/重复/超限/字符串伪 JSON/未知输出；node/tool output 不成为 Citation。
- SSE reasoning/agent_thought/未知事件、identity 编码、响应/事件/行/引用/回答上限、history 精确兜底、conversation ID 一致和 POST 单次。
- Dataset 不匹配、零引用知识成功、重复 Citation、冲突引用不足；formal `conflict` 只允许知识 intent、text、空 resultRef/contextUpdates 且至少两个不同目标 Dataset 来源。
- resultRef 当前轮次、conversation、owner、tenant、scope、classification、intent、capability 与 Evidence 绑定；Dify 文本伪造业务数字不影响结果。
- 七工具本地正常、鉴权、Origin、Content-Length/type/encoding、压缩、超限、slowloris、并发、速率和超时。
- CN5C 100/100；VIVO V60 80/70、CN7C 80/80、CN5C 100/100、Reno15 5G 12/37 均不可评分；AG23 解释；AI23 不执行。
- 知识命中、资料不足、规则冲突、缺参澄清、Dify 不可用、入口停止、API 重启恢复。
- 1440×900、1366×768、1024×768、390×844 无横向溢出，console 应用 warning/error 0。

## 回滚

1. 停止隧道，再停止 8040 工具入口并轮换工具 token。
2. 由主对话回滚 Dify 到已记录发布版本；不删除 PostgreSQL 事实。
3. 关闭正式 Dify profile，恢复已验收的 `local_mvp_scoring`。
4. `0005/0006` 仅在受控测试库验证 downgrade；正式数据按迁移与审计策略处理，不改写已应用 revision。

## 实施记录

- 2026-08-10：核对起点 `ed5ff32`、remote 0；仅存在任务开始前未跟踪 `.codex-imported/` 与 `artifacts/`。创建并切换 `codex/task-005c`。
- 2026-08-10：完整读取治理、任务、ADR、README、概要设计和详细设计相关章节；确认正式资料权威性与 legacy `unverified` 历史语义必须分离。
- 2026-08-10：应用内浏览器只读核验遇到目标工作区不可见；按分工不修改页面，转为输出可执行蓝图。
- 2026-08-10：实现 `local_mvp_dify`、严格 `outputs.answer` wrapper、正式 Citation/conflict 门禁、业务结果权威重建、Provider 会话关联与可恢复 dispatcher；默认/空配置仍保持零真实网络。
- 2026-08-10：新增不可变 revision `0005_task005c_dify_turn_binding`。数据库强制 `pending→dispatching→completed/failed` 状态机、当前 Job/Message 绑定、父记录反向保护、Provider conversation 跨会话隔离及 Provider message 唯一性；并发 Job 校验使用 PostgreSQL 行锁和确定性 `lock_timeout` 对抗。
- 2026-08-10：冻结企业草稿实际 14 节点、13 条边、三个互斥 Direct Reply 的非敏感 artifact；完整 QueryPlan validator、全量 comparison/data_quality 归一化、系统变量语法和 `formal-chat-output.v1` 均有可执行漂移门禁。
- 2026-08-10：主对话只在企业页面覆盖导入草稿并完成预览，仍未发布；本开发对话未修改或发布 Dify、未启动公网隧道、未执行真实 Service API smoke。
- 2026-08-10 remediation：`run_status` 由受控 `pageContext.activeRunRef` 确定目标；02 节点覆盖模型 `runRef`，缺失则澄清。`context_read` 读取并绑定同 tenant/owner/Conversation 的 PostgreSQL Job，formal API/Web 只渲染该类型化快照，绝不默认查询状态命令自身。
- 2026-08-10 remediation：新增不可变 revision `0006_task005c_run_status_task`，为 run-status Job 建立复合外键与正反向保护，并要求正式 completed turn 具有租户内唯一的 Provider task ID；formal adapter/dispatcher 在保存助手消息前执行相同门禁，legacy 历史路径保持兼容。
- 2026-08-10 remediation：保留 TASK-001/002 原有 LF 规则并追加 Dify contracts 与 Dify Tool OpenAPI；修复 IE 产品标识 grid 居中，桌面、折叠侧栏和移动 drawer 均有 Playwright 几何断言；新增无副作用、脱敏的临时隧道 verifier，真实隧道仍未启动。

## 完整验证命令与结果

| 命令/验证 | 实际结果 |
| --- | --- |
| `uv sync --frozen` | 退出码 0；43 packages |
| `uv run ruff check .` | 退出码 0 |
| `uv run pytest` | 退出码 0；487 passed，72 skipped（数据库测试由显式 profile 执行） |
| `uv run --env-file .env.task003.local pytest` | 退出码 0；559/559 |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 退出码 0；76/76；turn/provider/run-status 定向 17/17 |
| `uv run mypy apps src tests scripts` | 退出码 0；122 source files |
| formal contracts/adapter/tunnel verifier 定向 | 退出码 0；59/59；verifier 独立 12/12 |
| 契约产物漂移门禁 | 退出码 0；60/60，生成产物与跟踪版本一致 |
| `pnpm --dir apps/web install --frozen-lockfile` | 退出码 0 |
| `pnpm --dir apps/web contracts:check`、`lint` | 均退出码 0 |
| `pnpm --dir apps/web test` | 退出码 0；43/43 |
| `pnpm --dir apps/web build` | 退出码 0；最大首屏 chunk 430.14 kB，gzip 140.39 kB，无大于 500 kB warning |
| `uv run --env-file .env.task003.local python scripts/run_task005_playwright.py` | 退出码 0；强制自启动 8/8，覆盖真实 PostgreSQL、API 重启和桌面/平板/移动 |
| migration `0005→0006→0005→0006`、`alembic current/check` | 退出码 0；current=`0006_task005c_run_status_task (head)`；无漂移 |
| 真实 Dify Service API / 临时 HTTPS | 退出码 0 的隧道边界 verifier；企业 Chatflow 已发布；正式知识问答与 CN5C `score_query` → PostgreSQL → formal Web 均真实通过 |

人工浏览器验收使用显式 `local_mvp_dify` profile、真实 PostgreSQL、企业 Service API 和临时 HTTPS 工具入口完成；默认/空配置仍不读取 Provider 凭据或访问外部网络。自动化强制自启动 Playwright 的独立真实 PostgreSQL/browser 证据继续有效。

## 已知限制

- 当前唯一正式可执行评分只是 AG23 基础档位，不含 AI23 扣分和上层聚合。
- Dataset 是文档 RAG，不是结构化 TestRun 查询库；知识命中质量和资料权威性是不同维度。
- 临时隧道只适用于受控 MVP 验收，不是公司内网生产入口。
- 当前 quick tunnel 没有 SLA，演示前必须运行 verifier；长期运行需要公司内网可达的固定 HTTPS 工具入口。

## Review 起点与提示词

外部闭环已由真实 Dify Service API、临时 HTTPS 工具入口、PostgreSQL 权威评分和 formal Web 验收。该证据只覆盖 Deepseek-v4-flash 与当前已批准 Dataset/AG23 基础档位；不代表 TranAI、长期内网部署、AI23 或完整 KEI/KEP 评分已经完成。

- Review 起点：`ed5ff32`
- Review 终点：`HEAD`（提交后以 `ed5ff32..HEAD` 为完整独立审查范围）。

> Review TASK-005C 仓库侧准备。只审查，不修改代码或 Dify。请读取治理文件、ADR-0003/0007/0008/0009、TASK-005C 和 `ed5ff32..HEAD`；复跑正式 profile、Dify adapter/dispatcher、PostgreSQL、七工具 ingress、Web 与全部门禁。重点检查一次语义解析、确定性评分边界、`outputs.answer` 严格 wrapper、assistantPayload 与 resultRef 当前轮次绑定、Citation/Evidence 分离、Dataset 白名单、Provider 会话一致性、HTTPS 最小暴露、凭据/推理/原始正文泄露、API 重启恢复和 Dify 蓝图可执行性，按 P0-P3 输出 findings。

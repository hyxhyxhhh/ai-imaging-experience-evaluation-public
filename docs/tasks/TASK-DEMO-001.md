# TASK-DEMO-001 第一周基础问答 Web Demo 纵向切片

状态：review
实施者：Codex
审查：独立 Codex review 对话
关联里程碑：M0

## 背景和目标

在真实 Dify/TranAI 契约、账号和凭据尚未齐备的条件下，按 contract-first + fake-first 原则交付可在本机浏览器实际演示的 `/chat` 最小闭环。用户问题必须经过 FastAPI、结构化 ParsedQuery、AgentRouter、DifyGateway 和响应引用校验，页面显式区分演示能力与正式能力。

## 范围

- 建立 Python 3.12/FastAPI/uv 与 React/TypeScript/Vite 最小工程；
- 实现 Conversation、Message、ParsedQuery、Citation、AssistantAnswer、公开事件和统一错误契约；
- 实现鉴权占位上下文、Demo InMemoryRepository、FakeModelGateway、AgentRouter 和 FakeDifyGateway；
- 实现指定的健康、身份、会话、消息和 SSE API；
- 实现深色 `/chat`、固定导航/状态/输入、结构化回答、引用和运行记录；
- 覆盖成功、资料不足、规则冲突和不支持请求；
- 完成后端、前端、Playwright、多视口、浏览器和敏感信息验证。

## 非范围

- 不连接真实 Dify、TranAI、飞书、PostgreSQL、Redis 或对象存储；
- 不解析真实 XLSX/CSV，不识别页签，不映射字段，不计算或创建 ScoreResult；
- 不实现正式知识同步、完整 WorkflowRun、人工审批或报告发布；
- 不虚构 KEP/KEI 阈值、权重、公式、正式分数、准出线或产品结论；
- 不把 InMemoryRepository 宣称为持久化，不把浏览器请求取消宣称为工作流取消；
- 不修改 `knowledge_research/` 或现有业务/历史设计资料。

## 输入和依赖

- `AGENTS.md`、Codex 调整附录、MASTER PLAN、DECISION LOG；
- 正式详细设计 v1.4 文件正文 v1.5，重点为 1、3、4、8.5、8.8、11、12、13、15、18、24 章；
- `Dify知识库上传前数据清洗规则.md`；
- Python 3.12.6、Node 22.23.1、pnpm 11.9.0、Git 2.55.0；
- uv 0.11.32 通过 Astral 官方版本化安装脚本安装；
- Fake Demo fixture 只能使用脱敏且明确标识为 Demo 的内容。

## 修改模块

- 根工程：`pyproject.toml`、`uv.lock`、`.python-version`、`.env.example`、`README.md`；
- 后端入口：`apps/api/`；
- 契约和领域：`src/contracts/`、`src/imaging_domain/`；
- Provider 和观测：`src/provider_adapters/`、`src/observability/`；
- 前端：`apps/web/`；
- 测试：`tests/contracts/`、`tests/api/`、`tests/fixtures/demo/`、前端单测和 E2E；
- 文档：本任务、MASTER PLAN、必要 ADR。

## 契约/数据/状态影响

- Pydantic v2 是服务端 JSON 契约事实源，API JSON 使用 camelCase；
- 第一阶段 `agentKey` 只允许 `basic_qa`；
- 助手状态只允许 `success/insufficient/conflict/unsupported`；
- Citation `dataStatus` 只允许 `confirmed/candidate/insufficient`；
- ModelGateway 只提供受控 `agentKey/intent/entities`；服务端重新绑定原始问题、会话 ID 和当前知识版本；
- DifyGateway 输出必须匹配当前 trace、Provider、Demo 模式和知识版本；引用必须解析到当前版本的受控 fixture 注册表并符合状态策略；
- 受控 OpenAPI JSON 由 FastAPI/Pydantic 导出，前端 DTO 由 OpenAPI 生成并由漂移测试保护；
- Conversation/Message 仅保存在进程内存中，API 重启后清空；
- 不新增数据库 Schema、migration 或正式业务状态。

## 验收条件

- [x] `/chat` 可创建/进入 Demo 会话并完成问题到结构化回答的全链路；
- [x] 成功回答显示至少一条完整 Citation、知识版本、Provider、限制和 traceId；
- [x] 资料不足不猜测阈值、公式或分数；
- [x] 冲突回答显示候选冲突来源且不给唯一结论；
- [x] 发布正式报告或修改规则请求被标记 unsupported；
- [x] 页面始终显示演示环境、FakeProvider、演示数据和非正式结论；
- [x] 其他导航入口有稳定后续阶段页面；
- [x] 1440×900、1024×768、390×844 无横向溢出或输入遮挡；
- [x] 所有指定后端、前端和 Playwright 门禁实际通过；
- [x] 浏览器实际验证、控制台/网络检查和构建产物密钥扫描完成；
- [x] 根 Git 有独立 Demo 实现提交，根仓库无 remote；
- [x] 任务最终状态为 `review`，不自行标记 `done`。

## 必测用例

- 后端：live/ready、创建和读取会话、四类回答、非法 agentKey、success 缺引用、requestId/traceId、错误脱敏、Fake 零网络、OpenAPI/响应零密钥；
- 后端边界：模型改写服务端事实字段被覆盖；伪造引用、错误版本/Provider/traceId/demoMode 和不允许的数据状态被拒绝且不保存助手消息；
- 前端：`/chat`、快捷问题、来源、insufficient/conflict、重复提交、Enter/Shift+Enter、错误 requestId、持续 Demo 标识、后续导航；
- 就绪与契约：Real Adapter 未配置时 ready=503，前端显示“API 不可用”；OpenAPI 快照及生成类型无漂移；requestId 有脱敏日志关联；
- E2E：桌面成功、移动成功、资料不足、规则冲突和截图回归；
- 浏览器：首次加载、四个快捷问题、自定义中文问题、来源/运行记录、API 断开、刷新、桌面/移动、控制台和网络。

## 风险和回滚

- 风险：真实 Provider 契约未知。处理：默认只装配 Fake，实现 Real Adapter 未配置占位，不猜测 URL 或响应。
- 风险：Demo 被误解为正式能力。处理：API 和 UI 多处文字标识，答案带 limitation 与 `demoMode=true`。
- 风险：进程内数据丢失。处理：显式显示“重启后清空”，不宣称持久化。
- 风险：依赖下载或浏览器运行受系统环境阻塞。处理：保留真实错误，先修复配置；仅外部阻塞登记限制。
- 回滚：回退独立 Demo 提交即可；基线提交 `26e15d9` 保留，未引入外部状态或数据库迁移。

## 实施记录

- 2026-08-04：按指定顺序完整读取项目基线、正式详细设计、清洗规则和 README。
- 2026-08-04：确认根 `.git` 原为空目录，完成 `main` 初始化和资料基线提交 `26e15d9`。
- 2026-08-04：WinGet 安装 uv 超时且未落盘；随后使用 Astral 官方版本化安装脚本成功安装 uv 0.11.32。
- 2026-08-04：完成 camelCase Pydantic 契约、Gateway/Repository 边界、Fake fixtures、FastAPI API/SSE 与统一错误对象。
- 2026-08-04：完成 React `/chat`、固定导航与输入区、结构化回答、来源、公开运行记录、四类状态和后续阶段页面。
- 2026-08-04：完成后端、前端、Playwright 初轮修复验证，并使用应用内浏览器操作本机页面进行正常与故障场景验收。
- 2026-08-04：Ruff 发现测试 import 顺序并修复；Vitest 初轮误收集 Playwright spec，已通过测试发现范围隔离修复，未删除、跳过或放宽任何测试。
- 2026-08-04：一次并发门禁复跑因 Windows `.ruff_cache` 临时文件争用使 Ruff 退出；随后按原命令独立复跑退出码 0，代码检查通过。
- 2026-08-04：实现提交主题为 `feat: deliver first-week basic qa web demo`；Review 起点为基线提交 `26e15d9` 到该实现提交的完整 diff。
- 2026-08-04：独立 Review 判定暂不通过，登记 3 个 P1、3 个 P2、1 个 P3；任务保持 `review`，未标记 `done`。
- 2026-08-04：修复 ModelGateway 系统字段重绑定，并以同一 Demo fixture 构建版本化 Citation 注册表；Provider 输出的知识版本、Provider、traceId、demoMode、引用元数据及状态策略均在保存前确定性校验。
- 2026-08-04：未就绪状态改为 HTTP 503，前端增加检查中/可用/不可用三态；新增仅记录 requestId、错误码、Provider 和异常类型的脱敏结构化日志。
- 2026-08-04：重复引用 P1 以前置补丁 `4968195` 独立修复：所有 Citation knowledgeId 必须唯一，conflict 至少两个不同 ID；两个相同 `demo-conflict-candidate-a` 返回 502 且只保存用户消息。扩展接入另立 TASK-DEMO-002，本任务状态继续为 `review`。
- 2026-08-04：增加 FastAPI OpenAPI 导出、TypeScript 客户端类型生成与双向漂移门禁，消除手写 DTO 副本；截图 golden 移至受版本控制目录，运行产物继续忽略。
- 2026-08-04：修正 README 与 MASTER PLAN 的 Markdown 代码块；应用内浏览器复验 Fake 正常、API 断开、Real 未配置、1440×900 和 390×844，无横向溢出且控制台 warning/error 为空。
- 2026-08-04：最终后端门禁首次调用 `uv` 时，新 PowerShell 未继承 `%USERPROFILE%\.local\bin`，命令在解析阶段退出；随后显式使用 Astral 官方安装的 `uv.exe` 按原门禁串行复跑，全部通过。
- 2026-08-04：创建修复提交 `faecdb8 fix: harden demo contracts and reproducibility`；在 `tmp/clean-review-faecdb8` 从该提交建立 detached 干净 worktree，运行前 `tests/artifacts` 条目为 0，四张 golden 均由 `git ls-files` 确认为已跟踪。
- 2026-08-04：干净 worktree 重新创建 `.venv`、冻结安装前端依赖、通过契约漂移检查并复跑 Playwright 6/6；测试没有修改任何已跟踪文件。
- 2026-08-04：Git 解除临时 worktree 注册时遇到 Windows `Filename too long`，仅依赖目录有残留；确认目标严格位于项目 `tmp/` 后使用 PowerShell/.NET 长路径 API 清理，目标现已不存在，未触及主工作树。

## 完整验证命令与结果

本机命令执行日期：2026-08-04。当前 PowerShell 会话在执行 `uv` 命令前将 Astral 官方安装目录 `%USERPROFILE%\.local\bin` 加入 `PATH`；未使用全局散装 pip 或未知镜像。

| 命令 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 锁文件冻结安装，检查 34 个包 |
| `uv run ruff check .` | 0 | `All checks passed!` |
| `uv run pytest` | 0 | 26 collected，26 passed，0.55s |
| `uv run mypy apps src tests scripts` | 0 | 25 个源文件无问题 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | lockfile 已是最新，pnpm 11.9.0 |
| `pnpm --dir apps/web peers check` | 0 | 依赖 peer 关系无问题 |
| `pnpm --dir apps/web contracts:check` | 0 | OpenAPI 生成类型与受控文件一致 |
| `pnpm --dir apps/web lint` | 0 | 契约漂移检查与 ESLint 均通过，0 warning |
| `pnpm --dir apps/web test` | 0 | 1 个测试文件，10 tests passed |
| `pnpm --dir apps/web build` | 0 | TypeScript build 与 Vite production build 成功；JS 631.50 kB、gzip 205.91 kB，存在大于 500 kB warning |
| `pnpm --dir apps/web exec playwright test` | 0 | Chromium 单 worker，6 tests passed，14.3s；使用受版本控制的截图基线 |
| 干净 worktree：`uv sync --frozen` | 0 | 从 `faecdb8` 新建 `.venv`，冻结安装 34 个包 |
| 干净 worktree：`pnpm --dir apps/web install --frozen-lockfile` | 0 | 无既有 `node_modules`，从 lockfile 安装 340 个包 |
| 干净 worktree：`pnpm --dir apps/web contracts:check` | 0 | 生成类型与受控 OpenAPI 一致 |
| 干净 worktree：`pnpm --dir apps/web exec playwright test` | 0 | 运行前隐藏 artifact 为 0，直接使用 4 张已跟踪 golden，6 tests passed，16.4s |

Playwright 覆盖桌面成功回答/来源/运行记录/刷新、移动成功与导航收起、资料不足、规则冲突、1024 键盘自定义问题、API 网络失败 requestId。后端测试额外覆盖 success 缺引用拒绝、非法 agentKey、错误脱敏、SSE 公开事件、Fake 零 DNS/HTTP 和 OpenAPI 零 Key。

## 截图路径

截图保存在被 Git 忽略的 `tests/artifacts/web-demo/`：

- `desktop-success-1440x900.png`；
- `mobile-success-390x844.png`；
- `tablet-1024x768.png`；
- `insufficient-1440x900.png`；
- `conflict-1440x900.png`。

对应截图回归基线位于受版本控制的 `apps/web/tests/__screenshots__/chromium/chat.spec.ts/`；运行时 diff、报告、trace 和临时截图仍写入被忽略的 `tests/artifacts/web-demo/`。

## 浏览器实际验证

- 应用内浏览器实际打开 `http://127.0.0.1:5173/chat`，首次加载显示四个快捷问题和全部 Demo/Fake 标识；四个快捷按钮均为 enabled；
- 实际完成首期覆盖、规则来源、自定义中文、资料不足、规则冲突和不支持请求，成功答案含 Citation，冲突显示两个候选来源，资料不足未输出猜测分数；
- 实际展开运行记录与来源，运行记录只包含 7 个公开业务步骤，不含 Prompt、思维过程或 Provider 原始响应；
- 刷新后当前 API 进程内的 5 条回答仍可显示；后端重启后新会话为空，符合 InMemory 限制；
- 临时停止 8000 端口后提交问题，页面稳定显示 `API 请求失败` 与 `requestId: unknown-request`；随后恢复 API 并验证 ready=200；
- 以未配置的 Real Adapter 启动后，`/health/ready` 返回 503，页面显示 `Dify (未配置)` 与红色文字“API 不可用”；初次查询期间显示“API 检查中”，不会误报可用；
- 1440×900 与 390×844 实际浏览器检查无横向溢出；移动导航动画终态从 x=-232 收起到 x=0 展开；1024×768 由 Playwright 和截图回归验证；
- 正常恢复后的新浏览器页控制台 warning/error 列表为空；API 日志只见 `127.0.0.1` 会话、消息、事件和健康请求；Fake 零网络测试通过；
- 前端 `dist` 扫描 `DIFY_API_KEY/TRANAI_API_KEY/DIFY_APP_ID/DIFY_DATASET_ID/sk-*` 命中数为 0。

## 已知限制

- 真实 Dify/TranAI、持久化、上传、评分、复核和报告发布均未实现；
- Fake 数据不是正式业务知识；
- InMemoryRepository 在 API 进程重启后清空。
- SSE 为 Fake 模式下确定性即时事件，不是可恢复的正式 WorkflowRun；前端取消只终止当前 HTTP 请求；
- 上传入口明确禁用；其他导航仅为稳定“后续阶段”页面；
- Vite 构建成功但当前单一 JS chunk 为 631.50 kB（gzip 205.91 kB），后续正式页面增加时需做路由级拆包；
- 截图/录像/运行日志属于本地验收产物并被 `.gitignore` 排除。

## 实现自查

- 契约：Pydantic 是服务端事实源，JSON camelCase；受控 OpenAPI 和生成的 TypeScript 类型有漂移门禁；success 无 Citation 会被模型校验拒绝；第一阶段 agentKey 仅 `basic_qa`。
- 信任边界：ModelGateway 无法改写原始 query、conversationId 或 knowledgeVersion；DifyGateway 输出必须通过关联字段、状态策略和版本化 Citation 注册表校验后才可保存。
- 边界：Controller 不含 Fake 规则；Fake/Real 共用 Protocol，Real Adapter 在未配置时明确失败且不猜测私有 API。
- 安全：所有 Key 仅存在后端空配置名；错误对象脱敏；结构化错误日志不记录异常正文、路径、密钥或 Provider 原始响应；未保存 Prompt、思维过程或 Token；CORS 仅本地 5173。
- Git：ignore 探针覆盖 data/tmp/tmp_score_review/.env/node_modules/.venv/dist/log/report/upload/artifacts/.vite；敏感扩展跟踪数为 0；根 remote 为空。
- 扫描：工作树个人绝对路径命中 0，高风险密钥值命中 0，前端构建密钥标识命中 0；受控测试仅使用显式 synthetic sentinel。
- Diff：执行 `git diff --check` 并在提交前检查完整状态/统计；不包含 `knowledge_research/`、构建产物、运行时截图或日志；只包含 Playwright 受控 golden。
- 可复现性：修复提交在不含既有 `.venv`、`node_modules` 或隐藏 artifact 的 detached worktree 中通过契约检查与 Playwright；临时 worktree 已解除注册并删除。

## 待 Review 项

- 由新对话净上下文审查完整 diff；
- 复核首轮 3 个 P1、3 个 P2、1 个 P3 是否均已关闭，特别是干净 worktree 是否直接读取已跟踪 golden；
- Review 范围为原 Demo 提交 `34d18ba` 之后至当前 `HEAD` 的完整 diff；不得因修复已提交而自行把任务标记为 `done`；
- 复跑关键测试并实际浏览器验证；
- 重点核对 Pydantic/TypeScript 视图模型字段、Fake/Real 装配、引用与错误不变量、移动可访问性及 SSE 事件公开范围；
- 按 P0-P3 输出 findings，不在 review 阶段静默修改代码。

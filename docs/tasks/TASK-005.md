# TASK-005 领导演示级正式 Web 工作台与 PostgreSQL 会话闭环

状态：done
实施者：Codex
审查：独立 Codex review 任务或新对话
关联里程碑：M0

## 背景与目标

TASK-004 已建立独立 formal API target、PostgreSQL Conversation/Message、`202 + Job + persisted outbox SSE` 和显式 `local_mvp` profile，并于 `f372730` 完成治理关单。当前 Web 仍依赖 legacy 同步 DTO、进程内会话与第一周临时视觉。本任务把 `/chat` 切换到 formal OpenAPI 和 PostgreSQL 权威事实链，交付一个可供领导在本机浏览器连续演示、刷新恢复、API 重启恢复的正式工作台。

核心闭环：

```text
/chat
  -> 同源 Web 服务代理 /api/v1
  -> formal FastAPI Bearer 边界
  -> PostgreSQL Conversation/Message/Job/outbox
  -> 202 Accepted
  -> persisted SSE + bounded polling
  -> terminal status
  -> 重新读取 PostgreSQL 权威消息
```

## 范围

- 正式 Web 只使用 Pydantic formal OpenAPI 生成的 TypeScript 类型，不再依赖 legacy 同步回答 DTO。
- 建立只允许 loopback formal API 的 Vite 服务端代理；Bearer 只在服务端进程读取、注入，浏览器不能提供或覆盖身份头。
- 实现 PostgreSQL 会话创建、稳定分页列表、URL 选中态、刷新恢复、重命名、归档和 rowVersion 冲突处理。
- 正式消息列表默认返回最新 100 条窗口，通过不透明游标向前加载更早历史，不丢失最新结论。
- 实现 `202` 消息命令、稳定幂等键、乐观用户消息、持久事件重放、断线重连、事件去重、有界 polling 和终态权威刷新。
- 重构为领导演示级浅色工作台：可折叠会话侧栏、中央消息工作区、克制状态区、响应式 drawer、业务优先的消息与命令状态。
- 建立可扩展的正式 Assistant 内容渲染边界；本任务只展示后端实际返回的文本类型，不解析 Markdown 生成业务事实。
- 补齐 Vitest、强制自启动真实 PostgreSQL Playwright、浏览器人工检查、bundle 预算与安全扫描。

## 非范围

- 不登录、修改、发布或真实调用 Dify/TranAI，不执行真实 Dify smoke。
- 不实现工作簿解析、规则注册表、评分公式、正式分数、Citation/Evidence 持久化、复核或报告发布。
- 不新增 TestRun、ScoreResult、Finding、Review 或 Report 业务表，不修改 PostgreSQL Schema，除非出现本闭环无法绕开的事实缺口并另行冻结。
- 不把 TASK-004 的零网络本地命令处理器描述为知识检索、Provider 命中或正式评分。
- 不实现假的会话搜索、上传、语音、知识问答、评分卡、对比卡或报告入口。
- 不改变 legacy 后端回归资产，不启动 TASK-005A/B/C 或下一任务。
- 不读取或改写现有 `.env`、`.env.task003.local` 内容；不修改、清理或提交 `knowledge_research/`。

## 输入与依赖

- 起点：`f372730 docs: close TASK-004 after independent review`。
- 分支：`codex/task-005`，从 `f372730` 创建。
- TASK-002、TASK-003、TASK-004 均为 `done`；formal OpenAPI 与 PostgreSQL revision `0002_task004_public_event_replay` 是本任务事实源。
- 本机 PostgreSQL 16.14 仅监听 loopback；受控 local profile 和测试库由 TASK-003/004 建立。
- `knowledge_research` 固定 HEAD `59b8b513bb40909e214b2f47758d99336dcaca7b`，两处用户既有修改必须保持不变。

## 产品与知识语义

- 产品名采用“影像体验评测”，工作区名采用“AI 评测工作台”。
- 当前唯一 Dataset 资料权威性为 `department_approved`；准备质量与检索连接状态独立展示。
- formal 检索尚未接入时，页面只显示“知识服务待接入/未连接”，不能声称已完成知识检索或取得正式来源。
- 正式页面、前端生产 bundle 和正常业务路径不得出现第一周临时环境、Provider 或 synthetic fixture 产品标签；legacy 后端回归代码不因此删除。
- 本地零网络 formal Gateway 只证明命令恢复链，不生成引用、分数、ruleVersion、resultRef 或结构化业务卡片。

## 同源代理与鉴权契约

- 浏览器只访问相对路径 `/api/v1/...`，不接触 formal Bearer。
- Vite dev server 只从 Node 进程环境读取非 `VITE_` 的 `LOCAL_MVP_AUTH_TOKEN`；禁止 `loadEnv` 扫描本地 `.env`。
- 上游固定或严格校验为 `http://127.0.0.1:<port>`，禁止非 loopback、userinfo、query、fragment、任意 path 和动态目标。
- 仅代理 `/api/v1`；浏览器传入的 `Authorization`、Cookie 和身份/scope 头必须被移除，代理再注入受控 Bearer。
- token 缺失或不合规时 fail closed，不向上游转发。SSE 不缓存、不缓冲并支持 `Last-Event-ID`。
- token 不进入 `VITE_*`、JS bundle、DOM、Web Storage、URL、浏览器日志、截图、测试报告或 Git。

## UI 与状态契约

- 桌面为约 260px 可折叠会话侧栏 + 中央最大阅读宽度工作区；移动端侧栏为有焦点管理的 drawer。
- 会话 URL 为 `/chat/:conversationId?`，刷新时按 URL 恢复；不可见资源返回最小错误并回到可用会话。
- 草稿按 Conversation ID 分桶；错误、乐观文本、对话框、重试和提交锁按会话隔离。历史前进/后退与迟到异步回调不得把 A 会话临时状态带入 B。
- 事件进度是独立运行状态，不作为聊天气泡持久化展示。
- `queued/running/succeeded/failed/dead/cancelled` 直接来自 formal command/event 契约；客户端的 `retrying/timeout/offline` 是清晰标记的本地等待状态，不回写服务端事实。
- SSE 以 event ID 去重并携带 `Last-Event-ID` 重放；不可用时有限轮询 command status。切换会话和卸载必须清理 controller/timer。
- 终态后刷新 Conversation、Messages、Command 和 Events；服务端消息始终覆盖乐观占位。
- 浏览器取消等待只停止本地监听，不声称取消后端 Job。
- 当前 Assistant renderer 只渲染 `assistant_answer.markdown` 与 limitations；未来 citation/score/comparison/quality/clarification/report 使用独立 discriminated-union 组件，不从 Markdown 推断业务事实。

## 影响模块

- `apps/web/server/`、`vite.config.ts`：同源 loopback proxy 与 fail-closed 边界。
- `apps/web/src/api/`：formal OpenAPI aliases、HTTP client、SSE/parser、Query hooks 和命令恢复控制器。
- `apps/web/src/components/`、`pages/`、`styles/`：正式工作台、会话侧栏、状态栏、消息、composer、运行状态和错误边界。
- `apps/web/tests/`、Vitest/Playwright 配置与受控 golden。
- formal OpenAPI 记录 Message 的“最新窗口/向更早历史分页”语义；后端只修正该查询行为，不扩展业务域或数据库 Schema。
- `docs/adr/ADR-0006-formal-web-workbench-and-loopback-proxy.md`、README、MASTER PLAN、DECISION LOG 和本任务。

## 验收条件

- [x] Web 生产路径仅使用 formal OpenAPI、202 command、persisted event 和 PostgreSQL message；legacy DTO 不可被隐式接受。
- [x] 同源代理只允许 loopback `/api/v1`，剥离浏览器凭据/身份头、服务端注入 Bearer、缺 token fail closed，SSE 可重放。
- [x] 会话列表/创建/选择/URL/刷新/重命名/归档/rowVersion 冲突完整，归档会话不能继续发送。
- [x] 历史前进/后退、迟到 create/submit 回调和并发提交不会串用会话草稿、错误、对话框、乐观文本或锁状态。
- [x] 超过 100 条消息时默认窗口仍包含最新一轮；向前加载无重复、无缺失，刷新后最新窗口稳定。
- [x] 发送使用稳定 Idempotency-Key；重复点击、网络重连和精确重放不复制用户消息、助手消息或 Job。
- [x] 202 后显示乐观用户消息与独立进度；SSE/轮询覆盖终态，完成后重新拉取 PostgreSQL 权威消息。
- [x] Last-Event-ID、去重、跨会话隔离、断线 fallback、timer/controller cleanup 和 API 重启恢复通过。
- [x] 页面顶部展示会话标题、部门已批准、知识版本、API/知识状态；技术 ID 默认折叠。
- [x] 空态四个建议问题只填充输入，不预置答案；本任务未接知识时明确显示待接入。
- [x] 页面和生产 bundle 无第一周临时产品标签、假分数、假引用、假 Provider 或假结果卡。
- [x] 1440x900、1366x768、1024x768、390x844 无横向溢出、遮挡或控制台应用错误；键盘/IME/focus/aria-live/reduced-motion 通过。
- [x] formal API + PostgreSQL + Web proxy 强制自启动 Playwright 完成发送、持久恢复、重命名、归档、降级/恢复和一次 API 重启。
- [x] 首屏 JS chunk 均小于 500 kB；记录主要 chunk 原始/gzip 大小且不抬高 warning 阈值。
- [x] 默认 profile 继续零数据库/零外网；不读取或调用真实 Dify。
- [x] TASK-005 最终只进入 `review`，MASTER PLAN 不启动下一任务。

## 必测用例

### Vitest

- 会话 create/select/URL recovery/rename/archive 和 stale rowVersion。
- Browser history 前进/后退的错误、modal、草稿、乐观消息、迟到 create/submit 回调和会话级提交锁隔离。
- 最新消息窗口和“加载更早消息”的页序、去重、刷新恢复与滚动锚点。
- 202 accepted、稳定幂等键、重复点击、成功后权威刷新。
- SSE `Last-Event-ID`、断线重连、事件去重、跨会话隔离。
- polling fallback、timer/controller cleanup、切换会话 cleanup。
- succeeded/failed/dead/cancelled/local timeout/permission/API unavailable。
- Enter、Shift+Enter、中文 IME composition、自动增长和归档禁用。
- API error 的 requestId；状态不只靠颜色；移动 drawer/focus/可访问名称。
- 正式页面渲染与生产路径不含旧产品文案。

### Playwright 与真实 PostgreSQL

- 创建会话 -> 发送 -> 202 -> persisted event 终态 -> 助手消息。
- 页面刷新后会话/消息保留；formal API 重启后同一事实恢复。
- 重命名与归档；归档后输入被禁用且 API 拒绝新 key。
- API 不可用、degraded、恢复；正常 console warning/error/pageerror 为 0。
- 1440x900、1366x768、1024x768、390x844；移动 drawer、键盘发送和无横向滚动。
- 视觉证据：空态、处理中、完成、API 不可用、移动 drawer，写入被忽略的 `tests/artifacts/web-mvp/`。

### 回归与安全

- TASK-004 默认/真实 PostgreSQL/API/contracts/migration 全回归。
- formal OpenAPI/TypeScript 生成与漂移门禁；legacy 默认离线回归。
- proxy token、数据库 URL、真实凭据、身份头、思维过程、Provider raw、个人路径和受限正文不进入 Git/dist/日志/截图/fixture。
- `knowledge_research` HEAD、状态与两处用户修改指纹前后完全一致。

## 风险与回滚

- Vite proxy 仅用于本机 MVP，不是内网生产 BFF；内网部署需将同一 header 注入/allowlist 边界迁移到批准的 Web server/gateway。
- 当前 SSE endpoint 是持久事件的有限重放响应，不是无限长推送；客户端以有界重连和 command polling 补偿，不自行推测 Job 事实。
- dispatcher 与 API 同进程只适合本地 MVP；恢复事实仍在 PostgreSQL，未来独立 Worker 不改 Web HTTP 契约。
- 当前无正式 Citation/Evidence/result snapshot 持久化，Web renderer 保持文本-only；后续按正式 discriminated union 增量扩展。
- 回滚时恢复旧 Web build/入口，formal PostgreSQL 事实不删除；legacy app target 保持可独立启动。代码按逻辑提交逆序撤销。

## 实施记录

- 2026-08-06：核对起点 `f372730`、根工作树干净、remote=0，创建并切换到 `codex/task-005`；`knowledge_research` HEAD 和两处用户既有修改保持。
- 2026-08-06：完整读取治理文件、TASK-002/003/004、ADR-0003/0004/0005、概要设计、详细设计 Web/API/安全/测试/Dify 章节、README、formal OpenAPI/实现和 Wukong 调研结论。
- 2026-08-06：冻结本任务、ADR-0006 与 DEC-011；不执行真实 Dify、不扩展评分或后续业务域。
- 2026-08-06：formal OpenAPI 增加公开 SSE event Schema 引用；前端类型只从该 OpenAPI 生成，不再使用 legacy 同步回答 DTO。
- 2026-08-06：实现固定 loopback、严格路径白名单、header 清理、server-only Bearer 注入和 SSE 透传代理；缺 token 时不访问上游。新增启动器时进一步从 Node Web 子进程环境剥离数据库与 Provider 凭据。
- 2026-08-06：完成正式浅色工作台、游标会话列表、URL 恢复、rowVersion 重命名/归档、202 乐观消息、Last-Event-ID/去重/polling 恢复、终态权威刷新和移动 drawer；结构化结果边界保持 generated discriminated-union 扩展点，不解析正文提取事实。
- 2026-08-06：使用真实 PostgreSQL test DB、强制自启动 formal API 和 Web proxy 完成 Playwright 7/7；过程中实际停止/重启 API 后，会话和消息仍从 PostgreSQL 恢复。
- 2026-08-06：在应用内浏览器人工创建会话、发送自定义中文问题并刷新；桌面与移动视图无横向溢出，Web Storage/DOM 无 token，console warning/error 为 0。人工验收服务随后精确停止，5173/8000 不再监听。
- 2026-08-06：独立 Review 发现路由前进/后退会串用会话临时状态，以及超过 100 条时只显示最旧窗口两项 P1。修复后草稿按会话分桶，错误/对话框/乐观/重试/提交锁与迟到回调按路由 fencing；迟到创建不强制劫持用户新路由。
- 2026-08-06：formal Message API 改为无游标返回最新窗口、`nextCursor` 向更早历史推进，页内保持正序；Web 以 infinite query 合并去重并保持加载前的滚动位置。真实 PostgreSQL/API 已验证 102 条、最新 100 条、更早 2 条及刷新稳定性。
- 2026-08-06：remediation 复审继续发现旧路由的 `activeCommand=submitting` 可在迟到受理后残留。修复后任何 Conversation 路由变化都会丢弃不属于当前路由的本地命令阶段；不会取消或修改持久 Job，返回会话时只从 PostgreSQL 消息和持久事件恢复。新增 deferred POST → A/B history 切换 → 终态 → 返回 A 的确定性回归，并验证 B 路由与草稿不受迟到回调影响。

## 完整验证命令与结果

| 门禁 | 实际命令 | 结果 |
|---|---|---|
| Python frozen sync | `uv sync --frozen` | exit 0，43 packages checked |
| Ruff | `uv run ruff check .` | exit 0，All checks passed |
| 默认全量 | `uv run pytest` | exit 0，341 passed / 39 PostgreSQL-profile skipped |
| 真实 PostgreSQL 全量 | `uv run --env-file .env.task003.local pytest` | exit 0，380/380 |
| PostgreSQL 定向 | `uv run --env-file .env.task003.local pytest tests/database -q` | exit 0，43/43 |
| contracts | `uv run pytest tests/contracts -q` | exit 0，196/196 |
| API | `uv run pytest tests/api -q` | exit 0，最终 130/130（包含 13 个 formal offline 门禁） |
| mypy | `uv run mypy apps src tests scripts` | exit 0，91 source files |
| migration 往返 | `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | exit 0，base/head/base/head；current=`0002_task004_public_event_replay (head)`；check 无漂移 |
| pnpm frozen install | `pnpm --dir apps/web install --frozen-lockfile` | exit 0，pnpm 11.16.0，already up to date |
| OpenAPI 生成/漂移 | `pnpm --dir apps/web contracts:generate`；`contracts:check` | 两项 exit 0，重新生成后工作树无漂移 |
| 前端 lint | `pnpm --dir apps/web lint` | exit 0，0 warning |
| Vitest | `pnpm --dir apps/web test` | exit 0，26/26（3 files） |
| 前端 build | `pnpm --dir apps/web build` | exit 0，无大于 500 kB chunk warning |
| 强制自启动 E2E | `uv run --env-file .env.task003.local python scripts/run_task005_playwright.py` | exit 0，7/7，`reuseExistingServer:false`，真实 PostgreSQL |
| Markdown/引用 | tracked Markdown fence + required reference probe | exit 0，31 个 Markdown 围栏完整，10/10 治理/产物引用存在 |
| ignore/Git | `git check-ignore`、tracked env/artifact、remote、`git diff --check` | exit 0，10/10 ignore；仅 `.env.example` 跟踪；runtime artifact 0；remote 0；diff check 通过 |
| 安全扫描 | tracked Git + `apps/web/dist` + formal product source + ignored Web MVP artifacts | exit 0，真实 Key/私钥/认证数据库 URL/个人路径 0；dist 敏感与旧产品文案 0；formal source 旧产品文案 0；日志/截图/trace 高风险匹配 0；仅保留 2 条明确 synthetic 测试凭据 |
| 只读参考 | `git -C knowledge_research status` + SHA-256 | HEAD `59b8b513...ca7b`；两处用户既有修改仍为 `M`，哈希 `AD9935...8192F` / `13C4E4...13B27`，前后不变 |

主要生产 JS chunk：`ui-library` 430.14 kB / gzip 140.39 kB；`react-core` 220.11 / 70.39 kB；`data-client` 38.15 / 11.94 kB；`chat-workspace` 26.27 / 9.17 kB。未调整 Vite warning 阈值。

浏览器人工验收：首次加载、会话创建、自定义中文输入、Enter 发送、Assistant 终态、刷新恢复和移动 drawer 均通过；页面和 DOM 无旧临时产品文案，Web Storage 为空，DOM 无 token 名称，console warning/error 为 0。Playwright 另精确覆盖 1440x900、1366x768、1024x768、390x844。

### 独立 Review findings remediation 验证（2026-08-06）

| 门禁 | 实际命令 | 结果 |
|---|---|---|
| 前端路由/并发/历史定向 | `pnpm --dir apps/web exec vitest run src/root-app.test.tsx` | exit 0，24/24；覆盖 history 前进、错误/modal/草稿/乐观/本地命令阶段隔离、per-conversation lock、迟到 submit/create 不覆盖或劫持路由，以及 102 条消息 UI 分页 |
| formal offline/OpenAPI | `uv run pytest tests/api/test_formal_api_offline.py -q` | exit 0，13/13；Message cursor 语义仅出现在消息路由，会话分页未被改写 |
| 真实 PostgreSQL 长会话定向 | `uv run --env-file .env.task003.local pytest tests/database/test_formal_api.py -q -k latest_window` | exit 0，1/1；102 条消息的最新 100 条、更早 2 条、顺序、去重和刷新稳定性通过 |
| Python frozen sync / Ruff | `uv sync --frozen`；`uv run ruff check .` | 两项 exit 0，43 packages checked，All checks passed |
| 默认全量 | `uv run pytest` | exit 0，341 passed / 40 PostgreSQL-profile skipped |
| 真实 PostgreSQL 全量 | `uv run --env-file .env.task003.local pytest` | exit 0，381/381 |
| PostgreSQL 定向 | `uv run --env-file .env.task003.local pytest tests/database -q` | exit 0，44/44 |
| contracts / API / mypy | `uv run pytest tests/contracts -q`；`uv run pytest tests/api -q`；`uv run mypy apps src tests scripts` | 三项 exit 0；196/196、130/130、91 source files |
| migration 往返 | `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | exit 0，base/head/base/head；current=`0002_task004_public_event_replay (head)`；check 无漂移 |
| 前端 frozen/contracts/lint | `pnpm --dir apps/web install --frozen-lockfile`；`contracts:generate`；`contracts:check`；`lint` | 全部 exit 0；pnpm 11.16.0，OpenAPI/TS 无漂移，ESLint 0 warning |
| Vitest / build | `pnpm --dir apps/web test`；`pnpm --dir apps/web build` | 两项 exit 0；34/34；最大首屏 chunk 430.14 kB / gzip 140.39 kB，无 >500 kB warning |
| 强制自启动 Playwright | `uv run --env-file .env.task003.local python scripts/run_task005_playwright.py` | exit 0，7/7，`reuseExistingServer:false`，真实 PostgreSQL，API 停止/恢复与四档布局回归通过 |
| Markdown/引用/Git/安全 | tracked Markdown、必需引用、ignore、`git diff --check`、Git/dist/formal product 扫描 | exit 0；31 个 Markdown 围栏完整，7/7 引用存在，10/10 ignore，非预期真实凭据/私钥/认证数据库 URL/个人路径 0，dist/formal product 高风险与旧标签 0；仅保留 1 条既有 synthetic 数据库脱敏对抗 fixture |
| 只读参考/进程清理 | `knowledge_research` HEAD/status/SHA-256；5173/8000/8035 listener probe | HEAD `59b8b513...ca7b`，两处用户修改哈希仍为 `AD9935...8192F` / `13C4E4...13B27`；任务服务 listener 0，remote 0 |

本轮构建后主要生产 JS chunk：`ui-library` 430.14 kB / gzip 140.39 kB；`react-core` 220.11 / 70.39 kB；`data-client` 38.15 / 11.94 kB；`chat-workspace` 28.23 / 9.70 kB。未调整 Vite warning 阈值。

### 最终独立 Review 与关单证据（2026-08-06）

- 独立 Review 截止提交：`012bc8f`；结论：TASK-005 可以关闭，无剩余 P0-P3 finding。
- 两轮 remediation 已全部关闭：Conversation/路由草稿、错误、modal、乐观消息、提交锁和迟到回调隔离；Message 默认最新 100 条窗口及向前游标加载更早历史；A → B 切换后旧会话 stale `submitting` 状态清理并依赖持久事实恢复。
- `uv sync --frozen` exit 0（43 packages）；Ruff exit 0；默认 pytest `341 passed, 40 skipped`；真实 PostgreSQL 全量 `381/381`；mypy 91 files；`contracts:check`、lint 均 exit 0；Vitest `34/34`；build exit 0，最大 chunk 430.14 kB，无 >500 kB warning；强制自启动 Playwright `7/7`；migration `head → base → head → base → head`、current、check 均 exit 0且无漂移。
- 独立浏览器复验通过创建/发送/持久化、两会话草稿隔离、会话切换与刷新、移动侧栏及 390×844 无横向溢出；Web Storage 与 DOM 均无 `LOCAL_MVP_AUTH_TOKEN`，旧 Fake/Demo/test 产品标签命中 0。
- 应用自身 console warning/error 为 0。内置浏览器曾报告两条异步 `message-channel closed` 宿主/扩展错误；其不来自应用代码或网络链路，登记为浏览器环境噪声，不冒充应用通过或失败证据。
- 本轮验收服务已精确停止；5173、8000 均无监听。关单不访问 Dify、不读取 `.env`，也不启动 TASK-005A/B/C。

## 截图路径

- 运行产物：`tests/artifacts/web-mvp/`（被 Git 忽略）。
- 受控 golden：仅在人工核验无真实数据、凭据和内部标识后放入 `apps/web/tests/__screenshots__/`。
- 实际运行截图：`empty-1440x900.png`、`processing-1440x900.png`、`completed-1440x900.png`、`api-unavailable-1440x900.png`、`desktop-1366.png`、`tablet-1024.png`、`mobile-390.png`。
- 跟踪 golden：`formal-completed.png`、`formal-mobile-drawer.png`；均只含 synthetic 本地会话，不含 token、数据库 URL 或知识正文。

## 已知限制

- formal 知识检索未接入，本任务只能展示已批准资料的治理状态和知识服务待接入状态，不能生成来源回答。
- 无工作簿、规则注册表、确定性评分、Citation/Evidence 或正式结果 snapshot，因此没有评分/对比/质量/报告卡片。
- 本地 MVP 使用 loopback 固定 principal 与同进程 dispatcher；不代表多人内网认证或生产部署完成。
- Vite dev proxy 是本机 MVP 的服务端代理，不是批准的内网生产 BFF；部署前须在正式 Web server/gateway 复现 allowlist、header stripping、server token 和 SSE 边界。
- 当前 persisted SSE 是有限事件重放响应；客户端通过有界轮询补偿，尚未提供真正的长期推送连接或服务端 Job 取消。

## 实现自查

- 已基于 `f372730..HEAD` 检查代理信任边界、formal/legacy DTO 隔离、SSE/轮询恢复、会话切换 cleanup、响应式、bundle、安全和全部测试证据。
- 已基于 `0ceaf2a..HEAD` 额外审查两项 P1 remediation：路由临时状态与迟到回调 fencing、最新消息窗口与向前分页；没有修改 Dify、migration 或后续业务域。
- 已基于 `ce74fbd..HEAD` 复查旧会话 submitting 状态：路由切换清除本地阶段，迟到 POST 不能覆盖当前路由；返回后从持久终态消息恢复，composer 不再被空 command ID 永久锁定。
- 生产 Web 仅请求相对 `/api/v1`；代理上游固定 `127.0.0.1`，浏览器 Authorization/Cookie/身份头不能覆盖 server principal。
- Assistant renderer 只接受 formal Message union 的 `assistant_answer`，不从 Markdown 解析分数、引用或结构化业务事实。
- 默认测试未读取数据库或 Provider；真实 PostgreSQL 仅通过显式受控 profile 运行；未调用真实 Dify/TranAI。
- `knowledge_research` HEAD、两处用户修改和 SHA-256 与任务起点一致。

## 待 Review 项

- 同源代理是否真正 fail closed，且 token 未进入浏览器边界。
- 202/SSE/polling/权威刷新是否以 PostgreSQL 为事实，断线/切换/重启是否无重复和串线。
- history 前进/后退、迟到 create/submit 和并发会话提交是否仍可串用草稿、错误、modal、乐观文本或强制劫持路由。
- deferred submit 在切换路由后完成时，返回原会话是否仍可能残留 submitting/paused/error 本地状态，或错误禁用 composer。
- 超过 100 条消息时，最新窗口、向前游标、页内正序、去重、刷新恢复和滚动锚点是否稳定。
- 会话 rowVersion、归档和错误状态是否完整；UI 是否没有伪功能和旧临时产品语义。
- bundle 拆分、响应式、可访问性、浏览器 console 和截图是否真实。
- 默认零外部连接、真实 PostgreSQL集成和敏感信息扫描是否可信。

## Review 起点与提示词

- Review 起点：`f372730`。
- 实现提交：`0619558 feat: connect formal web workbench`、`8720972 test: verify PostgreSQL web recovery`、`6700473 test: cover formal web recovery states`；治理冻结提交：`97f5c9f`。
- findings remediation 实现提交：`8ad51df fix: isolate conversations and page recent messages`。
- stale command remediation 实现提交：`d24319e fix: clear stale command state across routes`。
- 最终独立 Review 范围：`f372730..012bc8f`。
- 两项原 findings 最小复审范围：`0ceaf2a..ce74fbd`；stale command 最小复审范围：`ce74fbd..012bc8f`。
- 最终独立 Review 结论：无剩余 P0-P3 finding，TASK-005 已完成关单。
- Review 提示词：

> Review TASK-005。只审查，不修改代码。请读取 AGENTS.md、Codex 调整附录、MASTER PLAN、DECISION LOG、ADR-0006、TASK-005 和完整 `f372730..HEAD` Git diff，并聚焦复审 `ce74fbd..HEAD`；复跑 formal OpenAPI 漂移、默认/真实 PostgreSQL 测试、Vitest、build 与 `reuseExistingServer:false` Playwright。重点对抗 deferred submit 在 A 路由进入 submitting 后切换 B、迟到受理并返回 A 时，是否仍残留本地命令状态或永久禁用 composer；同时检查 B 草稿/路由不被迟到回调覆盖，并回归 history 错误/modal/乐观消息/提交锁隔离、迟到 create 导航 fencing、超过 100 条消息的最新窗口与更早游标。继续核对 server-only Bearer、formal/legacy DTO、202/SSE/polling、PostgreSQL/API 重启恢复、bundle、响应式与凭据安全；确认未调用真实 Dify，按 P0-P3 输出 findings。

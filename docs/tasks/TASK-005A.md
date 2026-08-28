# TASK-005A 正式 Dify 资产冻结与最小 HTTPS 工具入口基础

状态：done

- 实施分支：`codex/task-005a`
- 起点：`acdca7d`
- 日期：2026-08-06

## 背景与目标

TASK-005 已完成正式 Web 与 PostgreSQL 会话闭环。后续企业 Dify 编排需要调用 FastAPI 业务能力，但不能把 formal API、数据库管理面、OpenAPI、健康检查、会话消息或静态文件暴露到临时 HTTPS 入口。本任务冻结唯一 Dify 资产和发布/回滚清单，并建立一个默认关闭、仅监听回环地址、只含七个白名单 POST 路径的服务端工具入口。

本地入口完成独立 Review 后，企业 Dify 页面编排和临时 HTTPS 隧道由 Review/规划对话另行执行。本任务不访问 Dify 页面、不创建公网隧道、不读取现有 `.env`，也不发起真实 Dify 请求。

## 已确认资产

- 企业管理域：`https://dify.example.com`。
- Service API：`https://dify-service.example.com/v1`。
- Chatflow App UUID：`1f989325-e591-4611-b5e6-0d9091067046`；`/info.mode` 必须为 `advanced-chat`。
- 唯一 Dataset ID：`afdc4fa9-818c-44d2-a481-f0ec9ed05442`。
- 当前模型：`Deepseek-v4-flash`。
- 资料权威状态：`department_approved`。结构化准备度和检索质量独立表达，不把已审批资料称为测试、演示或 `unverified`。
- 已核实节点：LLM、知识检索、直接回复、Agent、问题理解、问题分类器、条件分支、迭代、循环、代码执行、模板转换、变量聚合器、文档提取器、变量赋值、参数提取器、工具、HTTP 请求、列表操作。
- 旧 Dify Key 曾在聊天出现，禁止使用、复述或读取；后续轮换 Key 只进入 Git 忽略的本机配置。

## 范围

- 新增 ADR-0007，冻结企业 HTTPS 优先、临时可撤销隧道兜底和最小暴露面。
- 抽取可复用七工具 router/service 边界，legacy、formal 和专用入口不再通过挂载整个 legacy app 共享路由。
- 新增专用 FastAPI composition root 与安全启动器，只允许七个 `/api/v1/dify-tools/*` POST。
- 新增显式、默认关闭的 `dify_tool_ingress` profile；只绑定 `127.0.0.1`。
- 实现独立 Bearer、请求预检/限长、无 CORS、并发/速率/超时、脱敏日志和 `no-store` 响应边界。
- 提供不连接数据库、不调用外网、不产生虚构评分的未就绪业务能力实现。
- 生成无 server URL/token 的确定性离线七工具 OpenAPI 产物并建立漂移门禁。
- 更新 `.env.example`、README、MASTER_PLAN 和本任务证据。

## 非范围

- 不登录、修改或发布企业 Dify 页面，不运行真实 Dify smoke。
- 不创建、启动或配置公网/内网 HTTPS 隧道，不记录隧道 URL 或日志。
- 不实现工作簿解析、规则注册表、评分引擎、对比、质量分析或报告事实生产。
- 不返回 FakeBusinessCapabilityGateway 的 synthetic 结果，不生成 `83/100`、Synthetic-A/B、虚构 `resultRef`、公式、权重或阈值。
- 不暴露 formal API、数据库、`/docs`、`/redoc`、`/openapi.json`、健康检查、会话、消息、管理端点或静态文件。
- 不读取或改写现有 `.env`、`.env.task003.local`，不修改 `knowledge_research/`，不启动 TASK-005B/005C。

## 七工具契约

入口精确暴露以下路径，方法均为 POST：

1. `/api/v1/dify-tools/context_read`
2. `/api/v1/dify-tools/run_analyze`
3. `/api/v1/dify-tools/score_query`
4. `/api/v1/dify-tools/comparison_query`
5. `/api/v1/dify-tools/score_explain`
6. `/api/v1/dify-tools/quality_query`
7. `/api/v1/dify-tools/report_facts`

请求和响应继续使用 `BusinessCapabilityRequest/Response`、`QueryPlan`、`turnRef`、`conversationRef` 和 capability/intent 绑定矩阵。当前真实业务能力尚未接入，专用入口对七项能力均返回经过正式 Schema 校验的 `insufficient + text`，不返回 `resultRef`、事实、证据、上下文更新或 synthetic 标识；这表示能力尚未接入，而不是业务资料未获批准。

## 安全与运行契约

- 只有 `APP_ENV=dify_tool_ingress` 且显式启用时启动；默认、空配置和错误 profile fail closed，并保持零数据库、零外网。
- 启动器拒绝 `0.0.0.0`、主机名、IPv6 或任意非 `127.0.0.1` 地址。
- `docs_url`、`redoc_url`、`openapi_url` 全关闭；不安装 CORS。
- 带 `Origin` 的请求在读取正文前拒绝；浏览器提供的身份头不具有效力。
- 仅接受 `application/json`、`Content-Encoding: identity`、单一有效 `Content-Length`；拒绝 transfer encoding、压缩、缺失/非法长度和超过 32 KiB 的原始或解码后正文。
- 独立 `DIFY_TOOL_API_TOKEN` UTF-8 长度至少 32 字节，不得等于 `LOCAL_MVP_AUTH_TOKEN` 或 `DIFY_API_KEY`。
- 并发、每 token/入口速率和能力执行时间均有硬上限；429/503/504 使用统一脱敏错误对象。
- 日志只记录 requestId、工具名、状态码、耗时和错误码；所有响应 `Cache-Control: no-store`，不得出现 `Access-Control-*`。
- 隧道退出即失效；未来隧道 URL、访问日志、token、数据库 URL 和 Provider Key 均不得进入 Git。

## 影响模块

- `apps/api/`：公共工具 router/service、专用配置、composition root、安全 ASGI 边界和启动目标。
- `src/imaging_domain/`：非 synthetic 的未就绪业务能力 gateway。
- `scripts/`：专用本地启动与离线 OpenAPI 生成。
- `tests/api/`、`tests/contracts/`：边界、对抗、漂移和回归。
- `docs/api/`：受控七工具离线 OpenAPI。
- `.env.example`、`README.md`、治理文档。

## 发布与回滚清单

### 发布前（后续任务执行）

- 轮换并配置独立工具 token，确认不等于 local MVP Bearer 或 Dify App Key。
- 使用受批准企业 HTTPS 地址；若无可用地址，才启动临时、可撤销、最小暴露的隧道。
- 从跟踪的离线 OpenAPI 导入/核对七工具，不使用运行时在线 schema。
- 验证入口进程只监听 `127.0.0.1`，隧道只转发该入口端口。
- 逐项验证七路径、鉴权、限流、超时和脱敏错误；确认其它路径均 404。
- Dify 编排发布前保存 DSL/节点/连线/模型/知识库/功能开关基线。

### 回滚（后续任务执行）

- 首先停止临时隧道，再停止本地工具入口，使外部地址立即失效。
- 撤销/轮换工具 token，确认日志和产物未保留凭据。
- Dify 回滚到已记录的上一发布版本；不回滚或删除 PostgreSQL 事实。
- 专用入口问题不影响 formal Web/PostgreSQL 和 legacy 回归路径。

## 验收条件

- [x] 专用 app 路由集合精确等于七个 POST，不存在框架 docs/schema 路由。
- [x] default/empty/wrong profile、非 loopback、短 token和 token 复用全部 fail closed，且不连接数据库/外网。
- [x] Origin、鉴权、Content-Type/Encoding/Length/Transfer-Encoding、超限正文均在能力执行前受控拒绝。
- [x] raw/decoded 正文均不超过 32 KiB；压缩不能在限制前膨胀。
- [x] 并发、速率和超时使用确定性测试覆盖，429/503/504 脱敏。
- [x] 七工具各自校验 capability、intent、turnRef；Provider 输出重新通过 Pydantic 和绑定校验。
- [x] 专用入口不实例化 FakeBusinessCapabilityGateway，不返回 synthetic、fixture、83 分或虚构结果引用。
- [x] 离线 OpenAPI 两次生成逐字节一致，与跟踪产物一致，不含 server URL、token 或凭据。
- [x] legacy/formal/default Fake、真实 PostgreSQL和前端门禁保持通过。
- [x] `.env`、凭据、隧道信息、个人路径、Provider 原文和思维过程扫描无泄露。

## 必测用例

- 路由/method 精确集合；未知路径 404、非 POST 不执行能力。
- profile、bind host、port、token 长度与三类 token 互斥。
- 无/错误 Bearer、Origin、错误 Content-Type、缺失/重复/非法 Content-Length、chunked、gzip、deflate、超长正文、长度不一致和非法 JSON。
- receive spy 证明 header 拒绝不消费正文；gateway spy 证明所有拒绝不执行能力。
- 七 capability 正常请求、intent 错配、turnRef/sourceCapability/queryIntent 输出错配和非法响应。
- rate/concurrency/timeout 的确定性边界以及释放后恢复。
- 日志字段 allowlist、响应 no-store/CORS header stripping、错误不含请求事实或 token。
- import/app factory/错误 profile 零 DB、零 DNS/HTTP；offline artifact 确定性与安全。
- 全量 Python、真实 PostgreSQL、OpenAPI/TypeScript、Vitest 和 build 回归。

## 风险与回滚

- 风险：临时隧道误转发整个 formal 应用。缓解：专用 app 自身只注册七路由，未来隧道只能指向独立端口。
- 风险：HTTP 客户端先解压或缓冲超限正文。缓解：入口只接受 identity，纯 ASGI 边界先校验 headers，再有界读取原始 body。
- 风险：未就绪能力被误认为正式评分。缓解：专用 gateway 只能返回无 resultRef 的 insufficient，不产生业务事实或引用。
- 风险：速率/并发状态导致测试抖动。缓解：时钟与执行器可注入，测试不依赖固定 sleep。
- 回滚：删除专用启动目标/路由抽取并恢复 legacy/formal 内部路由组合；不涉及数据库 migration、Dify 资产或业务事实。

## 实施记录

- 2026-08-06：确认起点 `acdca7d`、根工作树干净、remote 为 0；创建并切换 `codex/task-005a`。
- 2026-08-06：完整读取治理、ADR、TASK-005、概要设计和详细设计相关章节；确认 `knowledge_research` 固定 HEAD 及两处用户修改，仅作只读核验。
- 2026-08-06：抽取公共七工具 router/service，新增默认关闭、loopback-only 的专用 composition root、安全 ASGI 边界、启动器、未就绪 gateway 和离线 OpenAPI；legacy/formal 回归继续使用原 gateway 语义。
- 2026-08-06：独立预审发现首个 `receive()` 不在硬超时内。现已将合法请求从第一次正文读取到路由/网关响应生成全部纳入同一硬超时，并在下游响应完成前缓存 ASGI 消息；超时只发送一个 `DIFY_TOOL_REQUEST_TIMEOUT` 504，不会发送部分响应或双响应。
- 2026-08-06：新增无正文永久等待、分块正文不结束两类原始 ASGI slowloris 对抗。两类请求均在 0.1 秒配置超时内取消 receive、保持 gateway 零调用、释放并发槽，随后同入口合法请求恢复为 200。
- 2026-08-06：首轮全量回归发现公共 service 显式捕获 Pydantic `ValidationError` 改变了 legacy 既有错误码；已收窄为只转换非模型/类型错误，恢复 legacy `OUTPUT_VALIDATION_FAILED` 兼容语义，并完成最终全量复验。

## 完整验证命令与结果

| 命令/检查 | 退出码 | 最终结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 43 packages checked |
| `uv run ruff check .` | 0 | All checks passed |
| `uv run pytest tests/api/test_dify_tool_ingress.py tests/contracts/test_dify_tool_openapi.py -q` | 0 | `43/43` |
| `uv run pytest` | 0 | `384 passed, 40 skipped`；仅显式 PostgreSQL 用例按默认 profile 跳过，离线门禁实际执行 |
| `uv run --env-file .env.task003.local pytest` | 0 | 真实 PostgreSQL 16：`424/424` |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL 16 定向：`44/44` |
| `uv run mypy apps src tests scripts` | 0 | 99 source files |
| 两次 `uv run python scripts/export_dify_tool_openapi.py` | 0 | 两次 SHA-256 均为 `93A875690F944C9F1E2D2BAB46707812F1E46B3FE51B5E846FC4708480C3EF59`，与跟踪产物一致 |
| `pnpm --dir apps/web contracts:check` | 0 | formal OpenAPI/TypeScript 无漂移 |
| `pnpm --dir apps/web lint` | 0 | ESLint 通过 |
| `pnpm --dir apps/web test` | 0 | Vitest `34/34` |
| `pnpm --dir apps/web build` | 0 | TypeScript 与 Vite production build 通过 |
| 专用进程真实启动 smoke | 0 | 仅 `127.0.0.1:8040` 监听；`context_read` 200，运行时 `/openapi.json` 404；精确停止监听进程和启动进程 |
| 端口收尾检查 | 0 | `5173/8000/8035/8040/8050` 均无监听 |
| Markdown 围栏与关键文件引用检查 | 0 | 33 个跟踪 Markdown 未闭合围栏 0；8 项关键产物缺失 0 |
| `git diff --check acdca7d..HEAD` | 0 | 通过 |

Playwright 未运行：本任务没有修改 Web 页面、浏览器交互或 formal 会话命令语义；仅 formal OpenAPI 的工具 Bearer 描述发生兼容性变化。相关风险由 formal/legacy API 全量、OpenAPI 漂移、Vitest 和 production build 覆盖，不把未运行的 Playwright 记为通过。

安全检查：`acdca7d..HEAD` 中有效 Dify/模型 Key、私钥、认证数据库 URL、个人绝对路径、Provider 推理标签和临时隧道 URL 命中均为 0；跟踪秘密 `.env` 为 0。未读取 `.env`；真实 PostgreSQL 验证仅将已忽略的 `.env.task003.local` 作为 `uv --env-file` 参数且未输出内容。未访问真实 Dify、未创建隧道。

只读证据：`knowledge_research` HEAD 仍为 `59b8b513bb40909e214b2f47758d99336dcaca7b`，且仍只有原有两处用户修改；`CLI命令说明.md` 长度 `11929`、SHA-256 `AD99352945A4B2D88EC2DCFB51D977AEA023D9E1024EC9CF8064CA527048192F`，`feishu-wiki-数据构建检索测试报告.md` 长度 `25235`、SHA-256 `13C4E4476D9929513D7F9EB27269B8492F448BD19B6AC7E278282DDAEC113B27`，与任务开始前一致。根 remote 为 0。

## 已知限制

- TASK-005A 不包含真实评分/分析能力；除受控状态外，七工具在专用入口均返回未接入语义。
- 本任务不证明企业 Dify 到本机的网络可达性，也不证明临时隧道、Dify Tool 导入或编排发布成功。
- 正式 Dify App Key、轮换工具 token 和临时隧道均由后续受控任务配置，不进入本仓库。

## 实现自查

- 专用 FastAPI 的运行时 `APIRoute` 精确为七个 POST；未知路径、docs、redoc、在线 OpenAPI、健康检查和非 POST 均不会执行 gateway。
- header 预检先于正文读取；合法请求的正文读取、解析、路由、gateway 和响应生成共用硬超时。响应先缓存后发送，超时不会形成部分/双响应；并发槽在所有异常和取消路径的 `finally` 中释放。
- raw ASGI slowloris、长度/编码/压缩、鉴权、Origin、速率、并发、输出绑定、非模型输出、日志字段和 no-store 均有对抗测试。
- 专用入口只注入 `UnavailableBusinessCapabilityGateway`，不创建数据库 Engine、不访问外网、不返回 synthetic/fixture/评分/resultRef。
- 离线 OpenAPI 只有七路径和独立 Bearer，不含 server URL、凭据或运行入口；formal/legacy 共享 router 后的既有错误码和测试保持不变。
- 首轮失败证据未计为通过；修复共享错误码兼容后，重新运行了最终默认与真实 PostgreSQL 全量门禁。

## 待 Review 项

- 专用 app 是否存在任何七路径之外的路由或间接挂载面。
- 请求限制是否在读取/解压正文和执行 capability 之前生效。
- token、日志、错误、OpenAPI 和构建产物是否存在泄露。
- 未就绪 gateway 是否可能产生 synthetic 或正式业务结论。
- legacy/formal 路由抽取是否保持原回归与 OpenAPI 契约。

## 独立 Review 结论

- 2026-08-06：独立 Review 审查 `acdca7d..09230dc`，未发现剩余 P0-P3 finding，TASK-005A 关闭。
- 定向入口与离线 OpenAPI：`43/43`；Ruff 通过；mypy 99 个源文件通过。
- 默认全量：`384 passed, 40 skipped`；显式真实 PostgreSQL 全量：`424/424`。
- 前端 contracts 与 lint 通过，Vitest `34/34`，production build 通过。
- 离线 OpenAPI 两次生成及跟踪产物 SHA-256 一致：`93A875690F944C9F1E2D2BAB46707812F1E46B3FE51B5E846FC4708480C3EF59`。
- 独立真实 Uvicorn 仅监听 `127.0.0.1:8040`；合法工具请求返回 200 `insufficient`，错误鉴权返回 401，`/openapi.json` 与健康检查均返回 404。停止后 `5173/8000/8035/8040/8050` 均无监听。
- 安全扫描无有效凭据、私钥、认证数据库 URL、个人路径、Provider 推理内容或隧道信息；`knowledge_research` HEAD、两处用户修改、长度和 SHA-256 指纹均保持不变。
- 本次关单仅更新文档；未读取环境文件内容，未访问 Dify、隧道或外网，未启动 TASK-005B/005C。

## Review 起点与提示词

- 起点：`acdca7d`
- 独立 Review 截止：`09230dc`
- 关单提交：本次 docs-only 提交。

> Review TASK-005A。只审查，不修改代码。请读取 AGENTS.md、Codex 调整附录、MASTER PLAN、DECISION LOG、ADR-0007、TASK-005A 和完整 `acdca7d..HEAD` Git diff；复跑专用入口对抗测试、默认/真实 PostgreSQL全量、OpenAPI 漂移、前端 contracts/lint/test/build。重点检查专用 app 路由是否精确为七个 POST、默认零 DB/零外网、loopback/profile/token 互斥、Origin/编码/长度/压缩/超限是否在读 body 和执行业务前拒绝、并发/限流/超时是否可确定复验、日志和错误是否脱敏、离线 OpenAPI 是否无 server/key，以及 dedicated ingress 是否绝不使用 FakeBusinessCapabilityGateway 或返回 synthetic 评分。确认未访问真实 Dify、未创建隧道、未修改 knowledge_research，按 P0-P3 输出 findings。

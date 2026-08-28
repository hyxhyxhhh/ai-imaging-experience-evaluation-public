# TASK-004 正式 FastAPI API skeleton、PostgreSQL 持久化接线与本地 MVP profile

状态：done
实施者：Codex
审查：独立 Codex review 任务或新对话
关联里程碑：M0

## 背景与目标

TASK-002 已冻结正式 contracts v1，TASK-003 已建立并独立验收 PostgreSQL 16、Alembic、租户/权限、Conversation/Message、Job 与 outbox repository 基线。当前可运行 Web Demo 仍由单文件 FastAPI composition、进程内 repository 和同步回答路径承载。本任务建立与 legacy Demo 清晰隔离的正式 API target，把本地 MVP 会话、消息命令、公开事件和身份接入 PostgreSQL，并形成可恢复、可幂等、可审计的 `202 + Job + SSE` 最小闭环。

## 范围

- 收敛 `apps/api/main.py` 为 composition 入口；legacy Demo 保留独立 app target 和完整回归。
- 建立显式 `local_mvp` profile、受控 trusted principal、PostgreSQL readiness、正式 OpenAPI 和本地 loopback 启动边界。
- 建立正式 `/api/v1` live/ready/me/system status、Conversation CRUD/cursor、Message cursor/command、command status 和公开 SSE 重放。
- 第一事务原子保存 user Message、Job 和 outbox；Provider/Fake 在事务外执行；第二事务只在输出通过正式契约后保存 assistant Message、公开事件并完成 Job。
- 建立生命周期受控、可停止、可重启恢复的本地 dispatcher；不使用 FastAPI `BackgroundTasks`。
- 建立显式幂等 bootstrap，创建或确认一个 synthetic 本地 tenant、user、role、permission scope；启动不自动 seed、不自动 migration。
- 保留七项 `/api/v1/dify-tools/*` 独立 Bearer/OpenAPI/Origin/限长边界，不修改 Dify 资产。
- OpenAPI 从 formal MVP app factory 确定性生成；前端 TypeScript 继续由生成物驱动并通过漂移门禁。

## 非范围

- 不启动 TASK-005，不改 Web 视觉或交互，不把现有 Web 切换到 formal API。
- 不登录、修改、发布或真实调用 Dify/TranAI，不执行真实 smoke。
- 不解析真实工作簿，不实现 TestRun、公式执行、正式评分、复核、报告发布或公网部署。
- 不新增后续业务域空表，不用进程内对象掩盖 Citation/Evidence 或业务结果持久化缺口。
- 不读取或覆盖现有 `.env`；不修改、清理或提交 `knowledge_research/`。

## 输入与依赖

- 起点：`f0a270a docs: close TASK-003 after independent review`。
- 分支：`codex/task-004`，从 `f0a270a` 创建。
- TASK-002、TASK-003 均为 `done`；TASK-004 启动时 MASTER PLAN 为 `ready`。
- 正式契约：`contracts.domain_v1`；数据库：PostgreSQL 16、SQLAlchemy 2、psycopg 3、Alembic revision `0002_task004_public_event_replay`。
- legacy `basic_qa`、`dify_test`、`orchestration_demo` 继续作为回归/回滚路径，不能隐式接收 formal DTO。
- `knowledge_research` HEAD 为 `59b8b513bb40909e214b2f47758d99336dcaca7b`；两处用户既有修改只核验状态和指纹。

## 已确认业务事实

- 唯一 Dify Dataset 中的资料已经部门审批，在 MVP 中的权威性状态为 `department_approved`。
- 权威性与准备/检索质量分开表达：资料可作为正式知识依据，不代表结构化准备、检索召回、定位或冲突处理已经理想。
- formal API 不输出“测试数据库、测试智能体、演示数据、FakeProvider、unverified”等产品语义；内部零网络实现只承担开发闭环，不能伪装成 Dataset 命中或正式评分。
- 只有实际命中预期 Dataset 且来源可定位时，回答才能声称使用已审批正式知识依据；无命中、定位不足或版本冲突分别返回 insufficient/conflict。
- 文档中的公式、权重和阈值可以是正式规则来源；正式分数仍只能由后续 FastAPI 确定性规则注册表/评分引擎生成。本任务不计算或伪造分数。

## API 与 profile 契约

- `legacy_demo`：默认、零数据库、零凭据、零真实网络；使用原 Demo app target。
- `local_mvp`：显式启用 PostgreSQL、formal app、固定 loopback bind、服务端 principal 和生命周期 dispatcher；配置缺失时拒绝启动或 readiness=503。
- import 不创建 Engine、不连接数据库、不执行 DDL；migration 和 bootstrap 都是显式命令。
- formal API 使用 Bearer 认证适配器验证本机 access token，再由服务端 tenant/user key 解析 trusted principal；请求不能提交 tenant/user/role/scope。
- JSON camelCase，列表为 `items/nextCursor/hasMore`；所有响应含 `requestId`，错误使用统一脱敏 envelope。
- 资源不存在、跨 tenant、跨 owner 或 scope 不可见统一返回最小 404；rowVersion 冲突和幂等冲突返回 409。
- `POST /conversations/{id}/messages` 必须携带 `Idempotency-Key`，返回 202、command/job/user message 引用和 status/events URL。
- SSE 只重放 persisted outbox 中白名单公开事件；`Last-Event-ID` 必须属于当前 tenant/conversation，否则最小 404。

## 事务、恢复与持久化契约

1. 第一事务：验证 principal、scope、clearance、owner 和 Conversation；按幂等 key 原子保存 user Message、queued Job、公开 outbox event。
2. Provider 调用：dispatcher claim Job 后在事务外调用确定性本地 Gateway；不得在数据库事务中访问模型、Dify、文件或网络。
3. 第二事务：输出通过正式 Pydantic/安全边界后，原子保存 assistant Message、完成事件、outbox 和 Job finish；非法/异常输出不保存助手消息，只保存脱敏失败事件并结束 Job。
4. 同 key 同请求返回首次 command/job/message 引用；同 key 异请求 409；并发重试不得重复 Message、Job 或 outbox。
5. dispatcher 使用 PostgreSQL lease duration、worker/token/attempt fencing；进程停止后 queued/过期 running Job 可由新进程恢复。
6. 当前九表以 `outbox_events` 作为 TASK-004 公开事件重放事实；不把它宣称为完整长期 Workflow event store。Citation/Evidence 详情只有未来持久化契约就绪后才能正式返回。

## 影响模块

- `apps/api/`：legacy/formal composition、routers、dependencies、middleware、profile/lifespan。
- `src/contracts/`：formal API、知识权威/准备/检索状态、命令和 SSE 公开模型。
- `src/imaging_domain/`：principal、application service、Gateway 和 dispatcher ports。
- `src/database/`：principal、Conversation cursor/owner、Job status、outbox replay adapter 和 UnitOfWork 接线。
- `scripts/`：bootstrap、formal OpenAPI、local MVP 启动/重启 smoke。
- `tests/api/`、`tests/database/`、CI/OpenAPI/frontend generated contracts。
- `docs/adr/ADR-0005-formal-api-local-mvp-composition.md`、DECISION LOG、README、MASTER PLAN 和本任务。

## 验收条件

- [x] 默认 import/startup 零数据库、零凭据、零真实网络；legacy Demo/Fake/Dify 离线回归保持。
- [x] `local_mvp` import 不连接/迁移；startup readiness 校验 PostgreSQL 可达、revision=head、principal 和 Provider/知识配置。
- [x] bootstrap 幂等创建最小 tenant/user/role/scope，不输出秘密、不扩大数据库角色权限。
- [x] formal live/ready/me/system status 契约、security 和错误模型进入 OpenAPI。
- [x] Conversation create/list/get/rename/archive 与 Message cursor 真实接 PostgreSQL并执行 tenant/scope/clearance/owner 边界。
- [x] Message command 的两段事务、Job lease/fencing、幂等/并发、失败恢复和 assistant 保存门禁通过真实 PostgreSQL 测试。
- [x] SSE `Last-Event-ID` 重放、非法/跨会话拒绝和私有字段过滤通过。
- [x] 重启 API 后 Conversation/Message/Job/Event 可查询，同 key 重试不重复。
- [x] formal/legacy DTO 与 app target 明确隔离；formal 不输出旧 Demo 产品语义。
- [x] 七项 Dify Tool API 安全/OpenAPI 回归保持。
- [x] OpenAPI/TypeScript 生成确定且无漂移；后端/前端全量门禁通过。
- [x] TASK-004 最终只进入 `review`，不启动 TASK-005。

## 必测用例

- default import、formal schema factory、缺配置、DB 不可达、旧/未知 revision、principal 缺失、非 loopback bind。
- bootstrap 首次/重复、角色/授权/scope/clearance、最小权限和无秘密输出。
- Bearer 缺失/错误、客户端 tenant/user/scope 注入、跨 tenant/scope/owner 统一不可见。
- Conversation cursor 同时间戳稳定性、limit、非法 cursor、rename/archive、stale rowVersion。
- 第一事务成功/故障同回滚；Provider 成功、非法输出、异常、超时；第二事务失败后 Job 可恢复且无伪助手。
- 同 key 同请求、同 key 异请求、并发双提交；用户/助手/outbox 各只有一份。
- Job 正常领取、lease 过期、旧 token、重启重领和 finish fencing。
- SSE 首次、断点、未知/跨会话 event ID、公开 payload 白名单和无 prompt/think/provider raw/SQL/路径/Key。
- formal OpenAPI security、headers、202、SSE、错误响应；legacy payload 不能被 formal DTO 接受。
- current legacy API、orchestration Tool API 和默认零网络回归。

## 风险与回滚

- 同路径存在 formal/legacy 响应差异：使用两个明确 app target，legacy 只用于回滚，TASK-005 只允许依赖 formal OpenAPI。
- 生命周期 dispatcher 与 HTTP app 同进程只适合本地 MVP；Job/lease 是恢复事实，未来可把 dispatcher 移到独立 Worker 而不改 API 契约。
- outbox 作为 SSE replay 源不等于完整 Workflow event store；事件 payload 严格白名单且只覆盖本任务 Conversation command。
- 本地固定 principal 只允许 loopback + Bearer；任何非 loopback/多人环境必须改用真实认证 profile。
- 回滚时切回 legacy app target；formal 数据留在 PostgreSQL，不自动删除。代码按逻辑提交逆序撤销，Schema 只用 Alembic。

## 实施记录

- 2026-08-06：确认 `f0a270a`、根工作树干净、remote=0，TASK-002/TASK-003=`done`、TASK-004=`ready`；创建 `codex/task-004`。
- 2026-08-06：完整读取 AGENTS、Codex 附录、MASTER PLAN、DECISION LOG、TASK-002、TASK-003、ADR-0003/0004 和正式设计第 12、15、18、24 章；确认任务只覆盖 formal API 与 PostgreSQL 接线。
- 2026-08-06：以 `apps.api.formal_main:app` 建立 formal target，将原 Demo 移入 `apps.api.legacy`，`apps.api.main` 仅保留兼容 re-export；formal import/schema factory 均不创建 Engine。
- 2026-08-06：增加 `local_mvp` 显式配置、loopback + 独立 Bearer、trusted principal readiness、幂等 bootstrap、Windows Selector 启动脚本，以及 PostgreSQL Conversation/Message/Job/outbox application service。
- 2026-08-06：实现 `202 + Job + persisted outbox SSE`、两段事务、命令幂等/并发保护、owner/scope/clearance 过滤、Job fencing 与重启恢复；Provider 调用严格位于事务外。
- 2026-08-06：新增 revision `0002_task004_public_event_replay`，只为 outbox Conversation 公开事件重放增加受控复合索引；未新增后续业务域表。
- 2026-08-06：正式 OpenAPI 成为生成事实源，声明 LocalMvpBearer、`Idempotency-Key`、`Last-Event-ID`、202、SSE 与统一错误；七项 Dify Tool API 保留独立 Bearer/Origin 边界。
- 2026-08-06：使用端口 8016 做两进程重启烟测。第一进程创建 Conversation、两条 Message、Job 和事件；停止后第二进程查询到同一事实并验证同 key 重放返回原 command。最终监听 PID 已清理，legacy 8000 健康。
- 2026-08-06：独立 Review `f0a270a..6376694` 暂不通过，发现 2 个 P1、2 个 P2：principal 永久缓存、max-attempt Job 永久 running、归档后精确重放被拒绝、configured import 提前创建 Engine。
- 2026-08-06：提交 `cf25c5f` 关闭四项 finding：HTTP/dispatcher 实时解析授权；PostgreSQL 原子终结耗尽 Job；归档只阻止新命令；Engine/Session/UoW 延迟到 lifespan。
- 2026-08-06：端口 8018 完成 remediation 双进程真实启动烟测；显式 bootstrap 后第一进程创建并完成命令，第二进程读取同一 Conversation/两条 Message 并精确重放原 command；两个 formal PID 均清理，legacy 8000 保持健康。
- 2026-08-06：第二轮独立复审新增 1 个 P1：同 tenant 的 dispatcher 领取/耗尽扫描未绑定 owner，A 可抢占并失败 B 的命令。提交 `d9982ee` 将 `ownerUserId` JSONB 过滤放入 PostgreSQL 原子 claim/expire 条件，增加无法归属命令的无事件安全终结，并在失败事件写入前二次校验 Conversation owner/scope。
- 2026-08-06：端口 8019 完成第二轮 remediation 双进程真实启动烟测；create/restart、持久化读取和精确幂等重放均通过，两个 formal 监听进程已清理，legacy 8000 保持 HTTP 200。
- 2026-08-06：第三轮独立复审新增 1 个 P1：max-attempt exhausted 事件仍只信任 payload conversationId，可污染同 tenant 另一 owner 的 Conversation。提交 `d93716a` 在 `_record_exhausted_event` 写 outbox 前调用 `get_for_owner` 校验 tenant/owner/scope；校验失败时 Job 保持 `dead`，不写任何 Conversation event。

## 完整验证命令与结果

| 命令 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 冻结依赖同步通过 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | `339 passed, 28 skipped`；跳过项全部为要求显式 PostgreSQL profile 的集成用例，离线配置门禁仍执行 |
| `uv run --env-file .env.task003.local pytest` | 0 | 真实 PostgreSQL 全量 `367 passed` |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL `32 passed` |
| `uv run pytest tests/contracts -q` | 0 | `196 passed` |
| `uv run pytest tests/api -q` | 0 | `128 passed` |
| `uv run mypy apps src tests scripts` | 0 | 89 个源文件通过 |
| `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | 0 | 受控测试库完成 `base -> head -> base -> head`；current=`0002_task004_public_event_replay (head)`；check 无漂移 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | pnpm 11.16.0，lockfile 无变更 |
| `pnpm --dir apps/web contracts:generate` | 0 | formal OpenAPI/TypeScript 生成通过 |
| `pnpm --dir apps/web contracts:check` | 0 | 无漂移 |
| `pnpm --dir apps/web lint` | 0 | 通过 |
| `pnpm --dir apps/web test` | 0 | Vitest `19/19` |
| `pnpm --dir apps/web build` | 0 | 通过；保留既有 653.76 kB chunk warning |
| `uv run --env-file .env.task003.local python scripts/local_mvp_smoke.py create`，停止 formal 进程后再执行 `restart` | 0 / 0 | 两阶段进程重启、持久化读取和幂等重放通过；最终 8016 无监听，legacy 8000 健康 |
| Markdown 围栏、治理引用、`git diff --check`、敏感信息/前端 dist/本地路径扫描 | 0 | Markdown 29 个/未闭合 0，引用 11/11，真实凭据/私钥 0，个人路径 0，dist 凭据/私有标记 0；唯一连接串命中是脱敏测试中的固定 synthetic URL |

未运行 Playwright：本任务未切换或修改 Web UI 行为；现有 Web 继续使用 legacy target。真实 Dify smoke 未运行，符合非范围。

## 独立 Review findings 与修复

1. **P1 principal 撤销后仍可访问：已修复。** `principal_dependency` 每次请求都重新解析数据库授权；readiness 在任何检查前清空旧值。dispatcher 在领取、处理和最终写入前重新解析 tenant/user/grant/role/scope，撤销后不再领取或保存助手消息。
2. **P1 max attempts 后永久 running：已修复。** `expire_exhausted` 使用 PostgreSQL 权威时钟在单条 UPDATE 中把过期且耗尽的 Job 置为 `dead`，清空 lease/fencing 字段并写 `MAX_ATTEMPTS_EXHAUSTED`。合法 command 同事务写公开失败事件；malformed payload 仍能进入终态且不泄漏原文。
3. **P2 归档抢先阻断幂等重放：已修复。** 先完成 owner/scope 可见性检查和 enqueue/replay 判定；精确 replay 返回首次 command，新 key 或同 key 异请求仍分别由 active/幂等门禁拒绝。
4. **P2 import 阶段创建 Engine：已修复。** 未注入 Engine 的 composition 不再构造数据库对象；lifespan `start()` 才建立 Engine/Session/UoW/service，`stop()` 释放自有 Engine，注入路径不被错误释放。
5. **第二轮 P1 同 tenant dispatcher 跨 owner 抢占：已修复。** `claim_next` 与 `expire_exhausted` 的最终 PostgreSQL 条件均绑定当前 principal 的 `ownerUserId`，合法 B 命令不会被 A 领取、增加 attempt、置失败或置 dead。缺少/非法/不存在 owner 的命令由独立原子隔离路径置为 `dead/COMMAND_OWNER_INVALID` 且不写 aggregate 事件；具备 owner 但 payload 畸形的命令由对应 owner 领取后安全失败。`_fail_claim` 写事件前还会通过 repository 确认 Conversation 的 tenant/owner/scope，无法绑定时只终结已 fencing 的 Job。
6. **第三轮 P1 exhausted 事件跨 owner 污染：已修复。** `_record_exhausted_event` 不再把 payload 中匹配当前 principal 的 `ownerUserId` 当作 aggregate 归属证明；写 `conversation.answer.failed` 前必须通过 `conversations.get_for_owner` 重新验证目标 Conversation 的 tenant、owner 和 allowed scope。验证失败只保留 PostgreSQL 已原子写入的 Job `dead` 终态，不写 outbox。

## Remediation 验证

| 命令/场景 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 通过 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | `340 passed, 35 skipped`；显式 PostgreSQL集成用例按 profile 跳过，离线 import/配置门禁执行 |
| `uv run --env-file .env.task003.local pytest` | 0 | 真实 PostgreSQL 全量 `375/375` |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL `39/39` |
| `uv run pytest tests/api/test_formal_api_offline.py -q` | 0 | `12/12`，包含 configured `formal_main` import 零 Engine |
| `uv run --env-file .env.task003.local pytest tests/database/test_formal_api.py -q` | 0 | `20/20`，含四类授权撤销、归档 replay、耗尽/malformed Job 对抗 |
| `uv run pytest tests/contracts -q` | 0 | `196/196` |
| `uv run pytest tests/api -q` | 0 | `129/129` |
| `uv run mypy apps src tests scripts` | 0 | 89 个源文件通过 |
| `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | 0 | `base -> head -> base -> head`、current=`0002_task004_public_event_replay (head)`、check 无漂移 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | pnpm 11.16.0，lockfile 无变更 |
| `contracts:generate`、`contracts:check`、`lint` | 0 | 全部通过，无生成漂移 |
| `pnpm --dir apps/web test` | 0 | Vitest `19/19` |
| `pnpm --dir apps/web build` | 0 | 通过；仅既有 653.76 kB chunk warning |
| formal 8018 双进程 create/restart smoke | 0 / 0 | 持久化与幂等重放通过；8018 已清理，legacy 8000 健康 |

## 第二轮 Remediation 验证

| 命令/场景 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 冻结依赖同步通过 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | `340 passed, 38 skipped`；跳过项均要求显式 PostgreSQL profile，离线门禁继续执行 |
| `uv run --env-file .env.task003.local pytest` | 0 | 真实 PostgreSQL 全量 `378/378` |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL `42/42` |
| `uv run --env-file .env.task003.local pytest tests/database/test_formal_api.py -q` | 0 | `23/23`；A/B claim、B 后续完成、A/B exhausted sweep、畸形/无归属终态和跨 owner 事件对抗全部通过 |
| `uv run pytest tests/contracts -q` | 0 | `196/196` |
| `uv run pytest tests/api -q` | 0 | `129/129` |
| `uv run mypy apps src tests scripts` | 0 | 89 个源文件通过 |
| `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | 0 | `base -> head -> base -> head`；current=`0002_task004_public_event_replay (head)`；check 无漂移 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | pnpm 11.16.0，lockfile 无变更 |
| `contracts:generate`、`contracts:check`、`lint` | 0 | 全部通过，无生成漂移 |
| `pnpm --dir apps/web test` | 0 | Vitest `19/19` |
| `pnpm --dir apps/web build` | 0 | 通过；仅既有 653.76 kB chunk warning |
| formal 8019 双进程 create/restart smoke | 0 / 0 | 持久化与幂等重放通过；8019 已清理，legacy 8000 为 HTTP 200 |

## 第三轮 Remediation 验证

| 命令/场景 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 冻结依赖同步通过 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | `340 passed, 39 skipped`；跳过项均要求显式 PostgreSQL profile，离线门禁继续执行 |
| `uv run --env-file .env.task003.local pytest` | 0 | 真实 PostgreSQL 全量 `379/379` |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL `43/43` |
| `uv run --env-file .env.task003.local pytest tests/database/test_formal_api.py -q` | 0 | `24/24`；篡改 A Job 指向 B Conversation 后，Job=`dead` 且 B event/outbox 无 `dead/failed`；正常同-owner exhausted 仍写受控事件 |
| `uv run pytest tests/contracts -q` | 0 | `196/196` |
| `uv run pytest tests/api -q` | 0 | `129/129` |
| `uv run mypy apps src tests scripts` | 0 | 89 个源文件通过 |
| `uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py` | 0 | `base -> head -> base -> head`；current=`0002_task004_public_event_replay (head)`；check 无漂移 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | pnpm 11.16.0，lockfile 无变更 |
| `contracts:generate`、`contracts:check`、`lint` | 0 | 全部通过，无生成漂移 |
| `pnpm --dir apps/web test` | 0 | Vitest `19/19` |
| `pnpm --dir apps/web build` | 0 | 通过；仅既有 653.76 kB chunk warning |

## 最终独立复审

- 审查范围：`bcb7d44..fef794b`，并核对 TASK-004 从 `f0a270a` 起的完整实现范围。
- 结论：独立复审通过，无新增 P0、P1、P2、P3 finding；Review 终点为 `fef794b`。
- 自编真实 PostgreSQL owner claim 对抗：A dispatcher 不处理 B Job；结果为 A 不处理、A 执行后 B Job 仍 `queued/attempt=0`，B 随后处理为 `succeeded` 并保存 `user + assistant`。
- 自编真实 PostgreSQL exhausted event 对抗：A Job payload 受控指向 B Conversation 后耗尽，Job 正确为 `dead`，B Conversation 未写跨 owner `dead` 事件。
- 既有针对性 PostgreSQL 回归 `10/10`、offline/import `12/12`；默认 pytest `340 passed, 39 skipped`，显式真实 PostgreSQL 全量 `379/379`。
- `uv sync`、Ruff、mypy 89 文件、前端 contracts/lint/Vitest `19/19`/build、migration `base/head/base/head`、current=head 与 Alembic check 全部退出码 0；build 仅保留既有 653.76 kB warning。
- 独立端口 8021 双进程 create/restart smoke 通过并已清理；复审确认工作树干净、高风险凭据 0、跟踪的本地 env 文件（不含受控 `.env.example`）0、remote 0。

## 已知限制

- 本任务不提供真实知识检索或正式评分；本地确定性 Gateway 只证明可恢复命令链路。
- 当前没有 Citation/Evidence 正式持久化表；formal API 不会用进程内数据伪造来源。
- 当前 local MVP 使用固定服务端 principal，只允许 loopback；多人/内网部署需要正式身份认证。
- 本任务不修改 Web，因此现有 Web 仍指向 legacy Demo，切换属于 TASK-005。
- 当前 dispatcher 与 API 同进程，只适用于本地 MVP；部署形态需要拆成独立 Worker 或明确单/多实例领取拓扑。
- `outbox_events` 只提供本任务白名单公开事件的有限重放，不是长期完整 Workflow event store。
- 知识权威状态可公开为 `department_approved`，但检索尚未接入 formal target；不能据此伪造 Citation、知识命中或正式分数。
- 前端生产 chunk 仍为 653.76 kB，超过 Vite 500 kB 建议阈值；本任务未做 Web 拆包。

## 实现自查

- 已检查 `f0a270a..HEAD`：formal route 不直接访问 SQLAlchemy，依赖 application service/UnitOfWork；legacy 与 formal app target/DTO 隔离。
- 已检查第一/第二事务和 Provider 事务外边界；失败路径不保存 assistant，Job/outbox 保留脱敏状态，重启可恢复。
- 已检查 tenant/owner/scope/clearance、rowVersion、稳定 cursor、幂等并发、lease token/attempt fencing 和跨会话 Last-Event-ID。
- 已检查 startup 不迁移/seed，bootstrap 显式且幂等，formal 固定 loopback，principal 由服务端解析，浏览器不能覆盖身份。
- 已检查正式 OpenAPI/生成类型和七项 Tool API 鉴权；错误、日志和 SSE 不输出 SQL、连接串、密钥、Provider raw 或思维过程。
- 已检查 `.env.task003.local` 仍被 Git 忽略，未读取/输出其内容；`knowledge_research` HEAD 和两处用户既有修改保持不变。
- remediation 对抗确认 disabled user、disabled tenant、revoked grant、expired grant 均返回脱敏 503，dispatcher 不领取旧授权 Job；readiness 不保留旧 principal。
- remediation 对抗确认第三次丢失 Worker 后 Job 原子进入 `dead`，旧 token 无法完成；malformed payload 不依赖 failure handler 解析也能终态。
- remediation 对抗确认归档后精确 replay 为 202 且 command 不变，新 key 和同 key 异请求为 409；configured module import 不创建 Engine。
- 第二轮 remediation 对抗确认同 tenant 的 A dispatcher 不领取、不增加 attempt、不失败或耗尽 B 的合法 Job；B dispatcher 可随后完成/终结自身 Job。缺失、非法或不存在 owner 的 Job 进入 `dead` 且无跨 owner 事件，失败事件写入前必须重新验证 Conversation tenant/owner/scope。
- 第三轮 remediation 对抗确认 A Job 即使在持久层被篡改为指向 B Conversation，A exhausted sweep 也只将 Job 原子置 `dead`，不会向 B 的 SSE/outbox 写 `dead/failed`；未篡改的同-owner exhausted 命令仍产生受控失败事件。

## 已完成 Review 项

- 完整 diff 与 formal/legacy app target 隔离。
- PostgreSQL 两段事务、幂等、owner/scope、Job fencing 与重启恢复。
- readiness/bootstrap/loopback/Bearer、SSE replay 和脱敏边界。
- OpenAPI/TypeScript 漂移、legacy 回归和默认零外部连接。

## Review 起点与提示词

- Review 起点：`f0a270a`。
- 首轮 Review 范围：`f0a270a..6376694`，结论为 2 个 P1、2 个 P2，均已修复。
- 最小 remediation 代码范围：`6376694..cf25c5f`。
- 第二轮 Review finding 起点：`bcb7d44`；最小代码修复：`bcb7d44..d9982ee`。
- 第三轮 Review finding 起点：`2837d01`；最小代码修复：`2837d01..d93716a`。
- 最终独立复审范围：`bcb7d44..fef794b`；同时核对 `f0a270a..fef794b` 完整任务范围。
- 最终结论：无新增 P0-P3 finding，TASK-004 满足关单门禁；后续治理关单提交不改变已审代码与审查终点。

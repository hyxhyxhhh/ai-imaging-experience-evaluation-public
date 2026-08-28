# TASK-003 PostgreSQL migration、租户基线与 repository skeleton

状态：done
实施者：Codex
审查：独立 Codex review 任务或新对话
关联里程碑：M0

## 背景与目标

TASK-001 已冻结 Python/FastAPI 根工程与只读知识参考行为，TASK-002 已冻结正式 contracts v1、状态机和受控 Schema。当前业务仍只使用 Demo `InMemoryRepository`，尚无正式 PostgreSQL migration、租户事实表或 repository adapter。本任务建立 PostgreSQL 16 的最小 M0 事实库纵向切片，以真实数据库验证租户隔离、乐观锁、任务租约和 transactional outbox，为 TASK-004 的 FastAPI 正式依赖注入提供稳定端口。

## 范围

- 在本机安装并受控配置 PostgreSQL 16，仅监听 `127.0.0.1`，使用 SCRAM，创建隔离的开发/测试数据库和最小权限角色。
- 加入并锁定 SQLAlchemy 2、Alembic、psycopg 3（含 binary/pool）及必要测试依赖。
- 建立异步 Engine/Session、显式配置、SQLAlchemy typed mapping、Unit of Work、migration 版本状态检查和 repository 错误映射。
- 建立首个 Alembic revision，只创建 `tenants`、`users`、`roles`、`user_roles`、`permission_scopes`、`conversations`、`conversation_messages`、`jobs`、`outbox_events` 九张 M0 表。
- 建立不依赖 SQLAlchemy 的 repository ports，以及 PostgreSQL Tenant/User、Conversation、Message、Job、Outbox 最小实现。
- 使用真实 PostgreSQL 16 验证 migration、Schema、租户隔离、乐观锁、cursor、幂等、`SKIP LOCKED`、lease 与 outbox 原子性。
- 保留现有 Demo InMemory 路径；默认 Fake profile 不加载数据库配置、不建立数据库连接。

## 非范围

- 不启动 TASK-004，不把 PostgreSQL repository 接入现有 FastAPI Demo、Worker、Web 或 Dify。
- 不建立 TestRun、WorkflowRun、ScoreResult、Finding、Review、Report、知识索引、Redis 或对象存储表。
- 不解析真实工作簿，不实现评分公式、正式评分、报告发布或真实 Dify/TranAI 调用。
- 不使用 SQLite、mock dialect 或 `create_all` 冒充 PostgreSQL migration/集成验证。
- 不读取或改写现有 `.env`；不修改、清理、提交或覆盖 `knowledge_research/`。
- 不配置 Git remote、不 push、不启动 TASK-004。

## 输入与依赖

- 起点提交：`7968fbe docs: close TASK-002 after independent review`。
- 分支：`codex/task-003`，从 `7968fbe` 创建。
- TASK-002 状态为 `done`；MASTER PLAN 的 TASK-003 启动状态为 `ready`。
- 正式契约事实源：`src/contracts/domain_v1`，重点为 `Classification`、`ConversationV1`、`MessageV1`、`MessageRole`、Conversation/Message 状态和 camelCase 边界。
- PostgreSQL 安装来源：winget 官方目录中的 `PostgreSQL.PostgreSQL.16`，发现版本 `16.14-2`；安装前本机无 PostgreSQL/Docker 命令或 5432 监听。
- 本机秘密文件：仅新建被 Git 忽略的 `.env.task003.local`，不得显示、提交或写入任务证据。
- `knowledge_research` clean HEAD：`59b8b513bb40909e214b2f47758d99336dcaca7b`；两处用户既有修改只核验状态和指纹。

## PostgreSQL 本地环境方案

- 服务版本 PostgreSQL 16，绑定 `127.0.0.1`，不监听公网或局域网地址。
- 密码认证使用 `scram-sha-256`；随机密码只进入 `.env.task003.local`。
- 数据库：`imaging_business_dev`、`imaging_business_test`，业务 Schema 名为 `imaging_business`。
- 角色：独立 migration owner、开发 runtime role、测试 runtime role；runtime 角色均非 superuser、不可建库、不可建角色、不可复制，权限限制在对应数据库/Schema。
- 连接使用 `postgresql+psycopg://`，host/port/user/password/database、池、statement timeout、SSL mode 全部配置化。
- 应用与测试使用 async psycopg；Alembic 通过显式命令执行，应用 import/startup 不自动升级。
- 后续内网迁移只替换连接配置、创建目标数据库/角色、执行 Alembic 与数据校验，不依赖本机盘符、用户名或安装目录。

## 影响模块

- `pyproject.toml`、`uv.lock`：数据库运行时/测试依赖。
- `.env.example`、`.gitignore`：仅空配置名与本机秘密文件边界。
- `alembic.ini`、`migrations/`：Alembic 环境、模板、首个 revision 和运行说明。
- `src/database/`：配置、metadata、模型、session、migration status、repositories 和 Unit of Work。
- `src/imaging_domain/`：不依赖 SQLAlchemy 的 repository ports、输入/输出 records 和稳定错误。
- `tests/database/`：真实 PostgreSQL migration、结构与 repository 集成测试。
- `docs/adr/ADR-0004-postgresql-repository-baseline.md`、本任务和 MASTER PLAN。

## 表、约束、索引与 repository 契约

### 表范围

1. `tenants`
2. `users`
3. `roles`
4. `user_roles`
5. `permission_scopes`
6. `conversations`
7. `conversation_messages`
8. `jobs`
9. `outbox_events`

所有租户级表显式包含 `tenant_id`；主键使用 PostgreSQL `uuid`。可变聚合根使用非负 `row_version bigint`。时间使用 `timestamptz` 并按 UTC 处理；JSON 使用受控 `jsonb`，不把所有字段退化为 JSON。

### 最小约束与索引

- `tenant_key` 全局唯一；角色 `code` 在 tenant 内唯一。
- `user_roles` 使用显式有效期，`valid_to > valid_from`；数据库阻止重复的当前有效授权。
- `permission_scopes.classification_clearance` 与正式 `Classification` 同步；项目/场景/来源/文档集合使用受控 JSONB；资源未配置 scope 默认拒绝。
- Conversation 对齐 `ConversationV1` 的 owner、status、source channel、classification、permission scope、消息时间、归档时间和 row version。
- Message 对齐 `MessageV1` 的 role、message type、content JSON、status、classification、scope、correlation ID 和稳定时间顺序；不创建 prompt、thought 或 provider raw 列。
- Job 包含状态、优先级、available time、attempt/max attempts、lease、heartbeat、唯一 idempotency key 和稳定错误码；领取索引支持 `status + available_at + priority`。
- Outbox 包含 aggregate、event type、受控 payload、created/published time 和 attempts；可与业务写入同事务。
- 所有外键列建索引；删除策略显式。会话归档不级联删除关联业务事实。

### Repository ports

- Tenant/User 按 tenant 边界读取。
- Conversation 创建、按 ID 读取、稳定排序列表、基于 row version 重命名/归档。
- Message 追加和 `(created_at,id)` 稳定 cursor 分页，查询同时约束 tenant、conversation 和 permission scope。
- Job 幂等入队；使用短事务与 `FOR UPDATE SKIP LOCKED` 领取；支持 lease/attempt 最小状态更新。
- Unit of Work 同事务保存业务写入与 outbox；任一失败整体回滚。
- 数据库错误转换为稳定、脱敏的 repository 错误，不返回 SQL、连接串、凭据或本机路径。

## 契约、数据与状态影响

- 本任务新增数据库物理事实源，但不改变 TASK-002 Pydantic/OpenAPI 对外契约。
- 数据库 CHECK 中由正式契约定义的枚举必须通过测试逐值同步；数据库适配器不得自行扩展语义。
- 现有 Demo InMemory 数据不迁移、不替换；PostgreSQL profile 仅在显式 migration/集成测试或后续正式 runtime profile 中加载。
- Alembic revision 是 Schema 唯一变更入口；禁止 `metadata.create_all()` 作为运行方案。
- 代码支持的 migration revision 高于数据库时只提示显式升级；数据库 revision 高于代码支持值时拒绝；两者都不自动写 Schema。

## Migration 与回滚策略

- 从空数据库执行 `upgrade head`，结构检查通过后才可使用。
- 初始 revision 的 `downgrade` 精确删除本任务创建的九张表和 Schema 内对象，不删除数据库、不递归处理非测试目标。
- 必须完成 `empty -> head`、`head -> base -> head` 三段真实命令验证。
- 任何测试清理只允许作用于 `imaging_business_test` 或本任务创建且名称经过白名单验证的临时测试目标。
- 代码回滚按逻辑提交逆序撤销；已经应用的开发 migration 使用 `alembic downgrade`，不手写临时 SQL 改历史 revision。

## 验收条件

- [x] PostgreSQL 16 安装完成，仅监听回环地址，SCRAM 生效；开发/测试库隔离，runtime 角色均非 superuser。
- [x] SQLAlchemy/Alembic/psycopg 依赖锁定；AsyncEngine/AsyncSession 配置化且默认 Fake profile 零数据库连接。
- [x] Alembic 从空库升级、回退到 base、再次升级均成功；应用 import/startup 不自动 migration。
- [x] 九张表、Schema、列类型、FK、CHECK、唯一约束和索引与冻结清单一致。
- [x] contracts-backed DB enum/CHECK 与 `contracts.domain_v1` 同步。
- [x] Tenant/User、Conversation、Message、Job、Outbox repository 契约和实现通过真实 PostgreSQL 集成测试。
- [x] tenant A 无法读取 tenant B 的用户、会话、消息和任务。
- [x] Conversation row version 冲突、稳定 message cursor、Job 幂等与双消费者 `SKIP LOCKED` 均验证。
- [x] Job lease 未过期不可重领、过期可重领；attempt/heartbeat 边界可追踪。
- [x] 业务写入与 outbox 同提交、同回滚。
- [x] 错误、日志、任务证据和 Git 不泄露有效凭据、数据库 URL、个人路径或本机数据目录；安装阶段一次已失效凭据回显事件已记录并完成全量轮换。
- [x] 现有后端/前端回归通过，Web/API 行为未变；独立 Review 无新增 P0-P3 后按治理流程进入 `done`。

## 必测用例

- migration 空库升级、head/base/head、revision 高于/低于代码、默认 import 不迁移。
- 表/列类型、FK 删除策略、CHECK/unique/index 名称和枚举同步。
- tenant/user 正常读取和跨租户拒绝。
- Conversation 创建、ID/列表、重命名、归档、陈旧 row version 冲突和稳定排序。
- Message tenant/conversation/scope 三重边界、同时间戳按 UUID 次序稳定分页、无越权漏数。
- Job 同 idempotency key 重放/冲突、两个并发 session 领取不同任务、lease 过期与未过期、attempt/heartbeat 更新。
- Unit of Work 业务记录与 outbox 成功同提交；显式异常时两者均回滚。
- 无效数据库配置/不可用数据库错误脱敏；公开错误和日志不含连接 URL、密码、SQL、本机路径。
- 默认 Fake profile import/API 回归没有 DNS/TCP/数据库连接。

## 安全与凭据边界

- 不读取现有 `.env`；只使用 `.env.task003.local`，且该文件被 ignore、未跟踪、内容不输出。
- `.env.example` 仅记录空数据库 URL、迁移 URL、runtime role、连接池、statement timeout 和 SSL mode 配置名。
- 不提交 PostgreSQL 数据目录、日志、dump、安装器、密码、URL 或 pgpass。
- migration/test 只使用 synthetic ID、用户名、tenant 和正文。
- 默认配置不得加载 DB 凭据；未知/缺失显式 profile 直接拒绝或保持 Fake，不发连接。
- `knowledge_research` 保持只读，前后 HEAD、porcelain 和两处用户文件 SHA-256 必须一致。

## 实施记录

- 2026-08-06：确认根仓库 HEAD 为 `7968fbe`、工作树干净、remote 为 0；TASK-002=`done`、MASTER PLAN TASK-003=`ready`。
- 2026-08-06：确认 `knowledge_research` HEAD 为 `59b8b513bb40909e214b2f47758d99336dcaca7b`，且仅有两处既有用户修改；记录其长度和 SHA-256，未读取为任务输入。
- 2026-08-06：完整读取治理文件、TASK-002、概要/详细设计、migrations 说明、Python 锁文件和正式 Conversation/Message/enum 契约。
- 2026-08-06：创建分支 `codex/task-003`。只读检查确认本机无 PostgreSQL/Docker 命令和 5432 监听；winget 官方目录提供 PostgreSQL `16.14-2`。
- 2026-08-06：通过 winget 可审计清单下载并校验官方 Windows 安装器（SHA-256 与清单一致），安装 PostgreSQL `16.14`。通过高优先级 `postgresql.auto.conf` 将生效的 `listen_addresses` 从安装默认值收紧到 `127.0.0.1`；HBA host 认证为 `scram-sha-256`，5432 只有一个 IPv4 回环监听。
- 2026-08-06：创建 `imaging_migrator`、`imaging_app_dev`、`imaging_app_test` 三个 LOGIN 角色，均为非 superuser、非 createdb、非 createrole、非 replication；创建 `imaging_business_dev` 与 `imaging_business_test`，撤销 PUBLIC CONNECT，并验证两个 runtime 角色无法跨库连接。
- 2026-08-06：首次生成本机 task env 时，PowerShell 数组序列化错误把多行配置写成单行，随后 `uv` 解析警告回显了当时凭据。立即将四个数据库角色凭据全部轮换，验证新凭据 4/4 可用、旧数据库凭据全部失效；仓库、安装日志和构建产物未保留这些值。该事件不隐去，也不把已失效值写入本任务。
- 2026-08-06：锁定 Alembic `1.19.0`、SQLAlchemy `2.0.51`、psycopg `3.3.4`；建立异步 Session、显式 migration status、九张 M0 typed mappings、领域 ports、PostgreSQL repositories 与 Unit of Work。默认 Demo 未接线数据库。
- 2026-08-06：创建 revision `0001_m0_postgresql_baseline`，从空库升级、降级到 base、再升级并执行 `alembic check`；revision 显式创建 Schema/扩展/表/约束/索引并给指定 runtime role 最小 DML 权限，不使用 `create_all`。
- 2026-08-06：真实 PostgreSQL 集成测试覆盖迁移状态、结构、默认拒绝 scope、重叠授权、租户隔离、乐观锁、稳定 cursor、幂等、`SKIP LOCKED`、lease 重领、outbox 原子性、错误脱敏和 Fake 零连接，共 `12/12` 通过。
- 2026-08-06：实现提交为 `4095df8`（migration/repository）与 `c19d14e`（真实 PostgreSQL 测试）；治理冻结提交为 `af2a5df`。
- 2026-08-06：首轮独立 Review 结论为暂不通过，发现 5 个 P1（幂等重放、过期 Worker、Conversation scope、classification clearance、共享扩展回退）和 3 个 P2（CI 跳过数据库测试、`last_message_at` 倒退、旧 revision 误判）；未修改代码，任务保持 `review`。
- 2026-08-06：同 idempotency key 的请求改用规范化 SHA-256 指纹比较：同 key 同请求返回首次 Job ID，同 key 异请求返回 `IDEMPOTENCY_CONFLICT`；新增 `request_fingerprint` CHECK。Job claim 新增每次领取唯一的 `lease_token`，heartbeat/finish 必须匹配 worker、token、attempt 和未过期 lease。
- 2026-08-06：Conversation create/get/list/rename/archive/append 全部显式接收授权 scope；消息查询同时验证会话 scope 与消息 scope。`permission_scopes.classification_clearance` 取代语义模糊字段，repository 与 PostgreSQL trigger 双层拒绝资源密级超过 clearance，消息密级不得超过所属会话。
- 2026-08-06：`btree_gist` 被定义为数据库级共享能力；downgrade 删除本任务 Schema/函数但保留扩展。开发库 base 状态实测 `extension=True`、`imaging_business schema=False`，随后重新 upgrade head 且无漂移。
- 2026-08-06：CI 使用隔离的 PostgreSQL `16.14` service 和无内置密码的临时 trust profile，创建最小 runtime role；`TASK003_POSTGRES_REQUIRED=true` 使配置缺失直接失败。数据库测试 fixture 分层后，默认 Fake 环境执行 4 个离线门禁、仅跳过 13 个显式 PostgreSQL 用例；CI/本机显式 profile 执行全部 `17/17`。
- 2026-08-06：乱序消息使用数据库 `greatest/coalesce` 保证 `last_message_at` 和 `updated_at` 单调不减；migration status 维护有序已知 revision 链，链内旧版本返回 `upgrade_required`，未知/多 head 返回 `incompatible`。
- 2026-08-06：remediation 过程中依次发现并修复 pytest-asyncio 动态 fixture 的嵌套 Runner、清理 fixture 未显式注入、审查期旧版同 revision 不含新函数以及 PL/pgSQL CASE 缺少括号四个测试/迁移问题；对应失败均未记为通过，最终从 base 重新升级并全量复跑。
- 2026-08-06：首轮 findings 的代码、migration、CI 与对抗测试修复提交为 `76c44c7 fix: harden PostgreSQL repository boundaries`；任务继续保持 `review`，等待新的独立复审。
- 2026-08-06：第二轮独立 Review 结论为暂不通过，发现 2 个 P1（finish 可回拨调用方时间绕过 lease、反向密级降级未受保护）和 1 个 P2（archive 可令 `updated_at` 倒退）；未修改代码，任务保持 `review`。
- 2026-08-06：Job repository 删除 claim/heartbeat/finish 的调用方 `now`，使用 PostgreSQL `clock_timestamp()` 判定 available/expired lease 并更新 heartbeat/finish 时间；worker、lease token、attempt 的 fencing 继续保留。数据库实测将 lease 设为已过期后，finish 和 heartbeat 均返回并发冲突，不能通过本地时间回拨恢复。
- 2026-08-06：migration 增加反向密级完整性：降低 `permission_scopes.classification_clearance` 前反查已有 Conversation/Message；降低 Conversation 密级前反查已有 Message。两类原始 UPDATE 攻击均由 PostgreSQL trigger 以 `23514` 拒绝，回滚不留非法关系。
- 2026-08-06：Conversation rename/archive 的 `updated_at` 改为数据库端 `greatest(current, clock_timestamp(), last_message_at, archive time)`；早于最后消息的合法归档时间不再使 `updated_at < last_message_at`。第二轮代码与对抗测试提交为 `08ca4e7 fix: enforce PostgreSQL authority boundaries`。
- 2026-08-06：第三轮独立 Review 结论为暂不通过，只发现 1 个 P2：claim/heartbeat 先 SELECT `clock_timestamp()` 再写入绝对 `lease_until`，两条 SQL 之间可发生 TOCTOU；已在真实 PostgreSQL 上用 700ms 语句间延迟复现。Review 未修改代码，任务保持 `review`。
- 2026-08-06：Job repository port 改为只接受正 `lease_duration`，不接受 Worker `now` 或绝对 `lease_until`。claim 改为单条 `WITH job_claim_candidate AS (... FOR UPDATE SKIP LOCKED) UPDATE ... RETURNING`，PostgreSQL 在该最终语句内以 `clock_timestamp() + duration` 写入租约、attempt、token 和 row version；heartbeat 同样在单条受 worker/token/attempt/未过期旧租约约束的 UPDATE 中生成新截止时间。实现提交为 `3b84bfd fix: make job lease updates atomic`。
- 2026-08-06：真实 PostgreSQL 对抗测试在 claim 和 heartbeat 最终 SQL 执行前分别注入 700ms 延迟，验证每条路径只有一条状态写语句、返回租约仍晚于数据库时钟。零 duration 被拒绝后，claim 不更改 queued/status/attempt/row version，heartbeat 不覆盖旧租约；原并发领取、过期拒绝、旧 token、重领与 finish 回归继续通过。
- 2026-08-06：物理 `jobs.lease_until timestamptz`、约束与索引不变，本轮无需新 migration；显式开发库 `head -> base -> head`、`current` 与 `alembic check` 均退出 0。
- 2026-08-06：第三轮独立 Review 对 `90f607c..fd63ac3` 完成只读复验，结论为无新增 P0-P3 finding。复验结果：真实 PostgreSQL database tests `19/19`，contracts + API `313/313`，默认全量 `328 passed, 15 skipped`，显式 PostgreSQL 全量 `343/343`；Ruff、mypy（72 files）、Alembic current=`0001_m0_postgresql_baseline (head)`、Alembic check=`No new upgrade operations detected`、`git diff --check` 与工作树检查均通过。确认 port 只接受正 duration，claim/heartbeat 的 PostgreSQL 原子租约边界及无效 duration 不变更状态均符合任务契约；TASK-003 据此关闭为 `done`。

## 完整验证命令与结果

实施完成后逐项记录实际命令、退出码和数量；未运行或受外部系统阻塞的项目不得写成通过。

| 命令 | 退出码 | 实际结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 官方 PyPI 首次下载超时后按同一来源重试成功；锁文件 frozen 同步通过。 |
| `uv run ruff check .` | 0 | 全仓库通过。 |
| `uv run pytest` | 0 | 默认 Fake/无数据库配置：`328 passed, 15 skipped`；4 个数据库离线配置/CI/migration 门禁已执行，只有显式 PostgreSQL 用例跳过。 |
| `uv run --env-file .env.task003.local pytest` | 0 | `343/343`，包含全部真实 PostgreSQL 第三轮 remediation 测试。 |
| `uv run pytest tests/contracts -q` | 0 | `196/196`。 |
| `uv run pytest tests/api -q` | 0 | `117/117`。 |
| `uv run --env-file .env.task003.local pytest tests/database -q` | 0 | 真实 PostgreSQL 16：`19/19`。 |
| `uv run mypy apps src tests scripts` | 0 | `72` 个源文件无问题。 |
| Alembic `empty -> head` | 0 | 开发库与测试库均从 base 成功升级到 `0001_m0_postgresql_baseline`。 |
| Alembic `head -> base -> head` | 0/0 | 精确验证目标库名后完成；base 保留共享扩展且业务 Schema 不存在，重新升级后 `alembic check` 退出 0、无漂移。 |
| 额外内联 base 状态探针 | 1 | PowerShell 对 `python -c` 内层 SQL 引号解析失败，产生 `SyntaxError`；未计为验收证据。数据库立即重新 `upgrade head`，共享扩展/Schema 的权威检查由同轮 PostgreSQL fixture 完成并通过。 |
| CI YAML 结构与 required profile 负向门禁 | 0 | YAML 可解析，PostgreSQL service/required gate 存在；显式 required 但缺配置时 pytest 退出 1，未被 skip。 |
| `pnpm --dir apps/web install --frozen-lockfile` | 0 | pnpm `11.16.0`，锁文件无变化。 |
| `pnpm --dir apps/web contracts:check` | 0 | OpenAPI/TypeScript 生成物无漂移。 |
| `pnpm --dir apps/web lint` | 0 | ESLint 零 warning。 |
| `pnpm --dir apps/web test` | 0 | Vitest `19/19`。 |
| `pnpm --dir apps/web build` | 0 | 构建成功；仅既有 `653.76 kB` chunk warning。 |
| `git diff --check` | 0 | 无 whitespace error。 |
| 敏感信息、数据库 URL、个人路径与生成物扫描 | 0 | 有效凭据、真实私钥、个人绝对路径、真实完整 DB URL、数据目录、安装器和日志跟踪命中均为 0；扫描到的一个私钥文本与一个含认证 DB URL 形状均为明确的否定断言/synthetic 安全测试并已人工核对；本机 task env 被 ignore 且未跟踪。 |

## 已知限制

- 本任务只建立 M0 基础事实表和 repository skeleton，不把现有 Demo 切换到 PostgreSQL。
- 当前只有单机 PostgreSQL 开发环境；内网 HA、PITR、托管证书、备份恢复和 RLS 生产策略属于后续部署任务。
- 本任务不建立正式业务结果表，不能宣称 TestRun、评分、复核或报告已经持久化。
- 当前租户隔离由 repository SQL 条件、复合 FK 和权限 scope 共同执行；数据库级 RLS 尚未建立，任何绕过 repository 的 SQL 权限必须继续受运行角色与后续部署策略约束。
- CI 的 PostgreSQL service 只存在于隔离的临时 runner，使用无持久凭据的 host trust 以满足“CI 不内置凭据”；这不是部署配置，本机/内网环境仍必须使用 SCRAM 和随机密码。
- `btree_gist` 是可共享的数据库级扩展，downgrade 有意保留它；如内网环境禁止应用 migration 创建扩展，需由 DBA 预置后再执行 revision。
- Windows 上 psycopg async 必须运行在 Selector event loop；Alembic 环境和 PostgreSQL 集成测试已显式固定，后续 Worker/API 正式接线仍需在 TASK-004 验证其进程事件循环。
- 安装阶段发生过一次已失效凭据被本地工具输出回显的事件；全部相关数据库密码已轮换且旧值失效，但聊天历史本身不可由仓库代码删除，独立 Review 应核对轮换与扫描证据。

## 实现自查

- 完整 diff 仅包含 TASK-003 治理、依赖、数据库 adapter、migration、测试与运行说明；未修改 API/Web 行为或 Dify。
- Pydantic/contracts 与 SQLAlchemy 解耦；领域 ports 不 import SQLAlchemy，默认 app factory 不 import/创建数据库 Engine。
- migration 显式、可回滚且无 `create_all`；高于代码的 revision 返回 incompatible，空/低版本返回 upgrade required，不自动写 Schema。
- repository 全部查询携带 tenant；Conversation 与 Message 同时要求受控 scope，空 scope 默认拒绝，clearance 由 repository 与数据库正向/反向 trigger 双层约束；错误不拼接 SQLAlchemy/psycopg 原始消息。
- 幂等重放比较完整请求指纹；Job 调用方只传 duration，claim/heartbeat 在最终单条 SQL 内使用 PostgreSQL 时钟生成 lease，并匹配 worker/token/attempt，不存在应用层时间校验与写入间的 TOCTOU；旧 fencing token 无法覆盖结果。
- Unit of Work 用同一 AsyncSession 提交业务写入与 outbox；异常路径测试确认同时回滚。
- `knowledge_research` HEAD、两处用户修改和 SHA-256 前后保持不变；本任务未修改或提交嵌套仓库。

## 独立 Review 结论

- 审查范围：`90f607c..fd63ac3`。
- 结论：通过，无新增 P0-P3 finding。
- 复验覆盖真实 PostgreSQL migration/租约原子性、tenant/scope 隔离、row version、cursor、`SKIP LOCKED`、outbox、默认 Fake 零数据库连接、配置与凭据边界；关键结果见实施记录和验证表。
- TASK-003 已满足独立 Review 门禁；下一项可执行任务为 TASK-004，本次关单未启动 TASK-004。

## Review 起点与提示词

- Review 起点：`7968fbe`。
- 已审实现范围：`7968fbe..fd63ac3`；第三轮 remediation 独立 Review 范围：`90f607c..fd63ac3`。
- 已执行的独立 Review 提示词：`Review TASK-003 third remediation。只审查，不修改代码。请读取 AGENTS.md、Codex 调整附录、MASTER PLAN、DECISION_LOG、ADR-0004、TASK-003 和 90f607c..fd63ac3 的完整 Git diff；在真实 PostgreSQL 16 上复跑 migration base/head 往返、默认无数据库 profile pytest 和显式 tests/database。重点审查 Job port 只接受正 lease duration，claim 是否通过单条 CTE + FOR UPDATE SKIP LOCKED + UPDATE RETURNING 原子生成 lease/attempt/token/row version，heartbeat 是否在单条受 worker/token/attempt/未过期旧租约约束的 UPDATE 中生成新 lease；复现至少 700ms 语句执行延迟，确认不能写入/返回过期新租约，无效 duration 不消耗 attempt、不更改 status/row version，heartbeat 失败不覆盖旧租约。同时回归 fencing token、过期 Worker、重领、幂等、租户隔离、SKIP LOCKED、outbox、默认 Fake 零连接与凭据安全，按 P0-P3 输出 findings。`

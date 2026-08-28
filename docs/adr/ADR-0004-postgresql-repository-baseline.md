# ADR-0004 PostgreSQL 业务库、事务与 repository 基线

状态：accepted
日期：2026-08-06

## 背景

TASK-001 已建立 Python/FastAPI 根工程，TASK-002 已冻结正式 Pydantic contracts v1 和状态机，但现有可运行 Demo 仍使用进程内存储。正式设计要求 PostgreSQL 是唯一业务事实库，Redis 只能唤醒和协调，大文件由 Storage 接口管理；应用不能用 SQLite、JSON 文件或 Redis 替代业务事实。TASK-003 需要先建立可迁移、可回滚、可真实集成验证的最小数据库边界，再由后续 TASK-004 接入正式 API。

## 决策

1. 业务事实数据库使用 PostgreSQL 16。开发机建立 `imaging_business_dev` 与 `imaging_business_test` 两个隔离数据库；业务对象位于 `imaging_business` Schema。后续内网可以映射为独立数据库或同名 Schema，但物理映射不得改变 repository 和 migration 契约。
2. Python 数据访问统一使用 SQLAlchemy 2 typed declarative mapping、psycopg 3 和 AsyncEngine/AsyncSession；不引入第二套 ORM，不把 SQLAlchemy 类型泄露到 `contracts` 或领域 ports。
3. Schema 变更只通过 Alembic revision。应用 import/startup 不调用 `create_all`、`upgrade` 或其他隐式 DDL；数据库版本低于代码时要求显式迁移，高于代码支持 revision 时拒绝使用。
4. PostgreSQL 连接配置只在显式 database profile、migration 命令或 integration test 中加载。默认 Fake Demo 不读取数据库环境变量、不创建 Engine、不执行 DNS/TCP 连接。
5. 所有租户级表显式保存 `tenant_id`。Repository 每个读写方法都要求可信 tenant context，并在 SQL 条件中同时约束 tenant；permission scope 只能收窄访问，空 scope 默认拒绝。
6. PostgreSQL `uuid` 用作实体主键，业务编码保持独立唯一字段；时间用 `timestamptz`，JSON 用 `jsonb`，可变聚合根用非负 `row_version bigint`。约束和索引采用 SQLAlchemy naming convention 生成稳定名称。
7. API/Worker 写入使用显式 Unit of Work。业务事实与 `outbox_events` 在同一数据库事务中提交或回滚；事务内不调用模型、Dify、文件系统或外部服务。
8. Job 的 PostgreSQL 行是任务事实源。领取使用短事务与 `SELECT ... FOR UPDATE SKIP LOCKED`，写入 lease owner/until、每次领取唯一的 fencing token、heartbeat 和 attempt。Worker 只传正数 lease duration，PostgreSQL 在最终原子写语句中用 `clock_timestamp() + duration` 生成 `lease_until`：claim 用单条 `WITH candidate ... FOR UPDATE SKIP LOCKED` + `UPDATE ... RETURNING`，heartbeat 用单条受 fencing 约束的 UPDATE。不接受 Worker 的当前时间或绝对截止时间；heartbeat/finish 还必须同时匹配 worker、token、attempt 和未过期 lease。Redis 未来只能发送唤醒信号，不能替代 Job 状态。
9. Repository 异常统一转换为稳定、脱敏的领域错误。调用方和普通日志不得获得 SQL、参数、数据库 URL、密码、驱动原始消息或本机路径。
10. 本任务只创建九张 M0 基础表：tenant、identity/role/scope、conversation/message、job/outbox。TestRun、Workflow、Score、Finding、Review、Report、知识索引、Redis 和对象存储留给后续任务，避免用空表宣称业务域已完成。

## 本地 PostgreSQL 安全方案

- 安装来源使用 winget 官方目录中的 PostgreSQL 16 包或 PostgreSQL 官方 Windows 安装程序。
- 服务只监听 `127.0.0.1`，host authentication 使用 `scram-sha-256`。
- migration owner、开发 runtime、测试 runtime 使用独立随机密码和最小权限；runtime 角色均非 superuser、不可建库、不可建角色、不可复制。
- 密码和完整连接 URL 只写入被 Git 忽略的 `.env.task003.local`，不进入命令证据、Git、日志、截图或回复。
- `.env.example` 只暴露空配置名；不提交数据目录、dump、日志、安装程序或 pgpass。

## Migration 与版本检查

- Alembic 使用显式 `DB_MIGRATION_URL` 执行；目标 Schema 和 version table 固定、可配置连接地址但不依赖本机安装路径。
- 初始 revision 必须从空库 upgrade 到 head，并可 downgrade 到 base 后再次 upgrade。
- `btree_gist` 是数据库级共享能力：upgrade 可用 `IF NOT EXISTS` 确保可用，downgrade 不删除它，避免删除 DBA 或其他应用预置的资产。
- migration 测试在精确确认的 `imaging_business_test` 上运行，不删除或重建其他数据库。
- 应用侧 migration status checker 只读取当前 revision；代码维护有序、不可重复的已知 revision 链，当前 head 才就绪，链中旧 revision 返回显式 upgrade required，未知/更高或多 head 返回 incompatible，不执行 DDL。

## Repository 边界

- 领域层提供 records、commands、cursor 和 Protocol；database adapter 层实现 SQLAlchemy 查询。
- Conversation 创建、读取、列表、重命名和归档都显式接收可信的授权 scope 集合；更新使用 `WHERE id=? AND tenant_id=? AND row_version=?` 并叠加有效 scope/clearance 条件，陈旧版本返回稳定冲突。
- Permission scope 使用 `classification_clearance` 明确表达最高可访问密级；资源写入和访问必须验证 scope 处于有效期、状态有效且 clearance 不低于资源密级。PostgreSQL 反向完整性触发器同时阻止 scope clearance 降到已有 Conversation/Message 之下，以及 Conversation 密级降到已有 Message 之下。
- Message 使用 `(created_at,id)` 稳定 cursor，并同时约束 tenant、conversation scope 和 message scope；补录旧消息、重命名和归档都不得让会话 `updated_at` 倒退或低于 `last_message_at`。
- Job 入队对完整受控请求生成规范化 SHA-256 指纹：同 key 同请求返回首次 Job ID，同 key 异请求返回稳定冲突；并发消费者必须领取不同记录，lease 未过期不得重领，过期可重领。无效 duration 在发 SQL 前拒绝；最终原子写入失败时不消耗 attempt、不改变 status/row version，heartbeat 失败不覆盖原租约。
- Outbox 只保存受控事件 payload，不保存密钥、模型思维或 Provider 原始响应。

## 影响

- TASK-004 可在不改变领域 ports 的前提下注入 PostgreSQL repositories，但本 ADR 不批准立即替换 Demo InMemory 路径。
- PostgreSQL 成为后续正式业务事实链的唯一持久化实现；SQLite 继续只允许 fixture/离线参考，不进入 repository 集成测试。
- 后续公司内网迁移只需创建最小权限角色/数据库、设置连接配置、运行 Alembic 和数据迁移校验，无需修改 Python 代码或本机路径。

## 被否决的替代方案

- 使用 SQLite 通过 repository 测试：无法验证 PostgreSQL JSONB、timestamptz、锁、`SKIP LOCKED`、约束和并发语义。
- 应用启动自动 migration：放大权限和上线风险，无法区分代码启动与 Schema 变更责任。
- 在 controller 中直接写 SQLAlchemy：会让领域契约依赖 ORM，难以测试租户/事务边界。
- Redis 直接承载任务状态：Redis 丢失会破坏恢复和审计，不符合唯一事实库原则。
- 只用 JSONB 保存所有业务字段：失去数据库类型、约束、索引和可维护的查询边界。

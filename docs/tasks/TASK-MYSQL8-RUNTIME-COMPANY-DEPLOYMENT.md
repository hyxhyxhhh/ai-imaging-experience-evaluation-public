# TASK-MYSQL8-RUNTIME-COMPANY-DEPLOYMENT

状态：completed（公司 MySQL 测试库单账号升级、受控 smoke 与真实 Formal Runtime E2E 已通过）

## 范围

- 目标仅为公司测试库 `db_utp_agent_test`；未访问 UAT、生产或 PaaS。
- 使用 Git ignored 的单账号 profile 和显式 `MYSQL_COMPANY_TEST_APPROVED=YES`。
- 不修改 PostgreSQL historical migrations、旧 `imaging_ai_phase2_*` 表或共享非项目对象；
  不执行 downgrade、stamp、清库、GRANT/REVOKE。
- 正式 runtime lineage 使用项目专属
  `imaging_ai_runtime_alembic_version`，不接管 Phase 2 的
  `imaging_ai_alembic_version`。

## 只读预检（2026-08-20）

- MySQL `8.0.45`，目标数据库为 `db_utp_agent_test`；InnoDB 可用。
- 账号拥有该库的 `ALL PRIVILEGES`（本次未申请或提升任何权限）。
- 数据库默认 charset/collation 为 `utf8mb4` / `utf8mb4_unicode_ci`；正式 runtime
  对象自身固定为 `InnoDB` / `utf8mb4` / `utf8mb4_0900_ai_ci`。
- 默认新会话为 `REPEATABLE-READ` / `+08:00`；应用连接显式设置为
  `READ COMMITTED` / `+00:00`，并在受控 smoke 中真实断言通过。
- 已确认旧 Phase 2 version table 为 `0001_company_phase2_minimal`，正式 runtime
  version table 为已确认的项目部署 `0002_job_claim_projection`。旧 runtime 遗留两个
  procedure；本次没有创建、修改或调用它们，新的 Python runtime 也不含
  `CALL imaging_ai_*`。

## 部署结果

- 仅执行 `mysql_runtime` 的单向 `upgrade head`：
  `0002_job_claim_projection -> 0029_feishu_conv_time`。
- 没有执行 `CREATE TRIGGER` 或 `CREATE PROCEDURE`；没有创建 trigger。
- 升级后 runtime version table 为 `0029_feishu_conv_time`。
- 正式 runtime 有 23 张业务表，加项目 runtime version table 共 24 个正式对象；
  它们有 43 个 FK 与 101 个不同索引。没有 phase2 对象被更改。

## 受控验证

- 显式应用 session 下，Base Runtime 的 `message-command.v1` 幂等 enqueue、
  `SKIP LOCKED` claim 与 heartbeat 成功。
- Scoring append-only source seed、Dify turn register/dispatch/complete、Feishu
  ingress/delivery/outbox repository 的读 smoke 均成功。
- 上述所有写入都包含在单一显式事务中；rollback 后以 tenant key 复查为零残留。
- 本地隔离 MySQL 的完整 Runtime/PG contract 回归仍为 48 passed，PostgreSQL 回归为
  89 passed；公司库本轮不运行会持久化大量 append-only fixture 的完整套件。

## 后续门禁

- 公司仍只有一个账号，因此 migration/runtime 双账号最小权限隔离及 runtime
  `SELECT + EXECUTE` 专属权限仍为 pending，需 DBA 提供独立 runtime identity 后复验。
- 该验证不等同于生产切换授权。

## 公司 MySQL Formal Runtime 真实 E2E（2026-08-20）

- API 与 Feishu worker 新增显式远程测试库门禁：只有
  `MYSQL_COMPANY_TEST_APPROVED=YES` 且 URL 的 host、port、database 与 Git ignored
  profile 精确匹配时才允许连接；配置错误会 fail closed，不会回退 PostgreSQL。
- API readiness 为 HTTP 200；database、migration、provider 分别为
  `mysql_runtime_available`、`migration_current`、`local_command_processor_ready`。
  正式运行连接实际为 `READ-COMMITTED`、session `+00:00`。
- 真实飞书单聊完成一条成功链：ingress `command_submitted`、job `succeeded`、Dify turn
  `completed`、delivery `delivered/final`，并生成 outbox 与成功 delivery attempts。
- 真实飞书群聊完成一条成功链，验证 group chat、mention、会话隔离与正确群回复。另一次群聊
  遇到真实 Dify 45 秒超时，按冻结语义落为 job `dead` /
  `DIFY_DISPATCH_OUTCOME_UNKNOWN`，并发送失败卡片；没有伪造成功结果。
- 三次 callback 均形成一条 ingress 对应一条 job 和一条 delivery；单聊、群聊使用不同
  conversation。对最新真实 callback 执行同 event/message replay 后，没有新增 job，幂等成立。
- 在正式 Repository 的单一事务中实测 claim、lease expiry、takeover、heartbeat、finish
  fencing：旧 worker token 不能 finish，新 worker 可以完成；随后 rollback，受控 sentinel
  facts 为零残留。
- 公司库最终保留 23 张正式业务表及
  `imaging_ai_runtime_alembic_version`，revision 仍为 `0029_feishu_conv_time`，0 trigger。
  两个早期遗留 routine 未创建、修改或调用；`src/mysql_runtime` 不存在
  `CALL imaging_ai_*` 依赖。
- 最终安全复核确认旧 Phase 2 revision 仍为 `0001_company_phase2_minimal`，五张 Phase 2
  表计数仍为 tenants 1、users 1、jobs 0、conversations 1、messages 3。所有本轮写入仅限
  `imaging_ai_*` 正式对象，没有修改共享库非本项目对象。
- 本轮回归：MySQL Runtime 与 PostgreSQL/MySQL 正式 contract `48 passed`；PostgreSQL
  Base/Scoring/Dify/Feishu Repository `63 passed`；Formal API、Dify dispatcher、Feishu
  adapter/delivery/worker `146 passed`；均无 skipped、xfail 或 failed。

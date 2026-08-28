# TASK-MYSQL8-RUNTIME-FORMAL 本地隔离 MySQL 8.0 正式基础 Runtime Schema

状态：in_progress
分支：`codex/mysql8-phase3c-scope-classification`

## 目标

在仅监听 `127.0.0.1` 的隔离 MySQL 8.0 实例中，交付独立 `mysql_runtime`
Alembic lineage 的正式基础 Runtime Schema。它只创建 `imaging_ai_*` 对象和
`imaging_ai_runtime_alembic_version`，并以 migration/runtime 两个最小权限账号验证。

## 范围与不变量

- 基础对象为 tenant/user/role/scope/user_role/conversation/message/job；所有关联以复合外键或受控 procedure 验证 tenant、owner、scope、classification 与 channel 同源。
- user role 使用 guard row + `SELECT ... FOR UPDATE`，active 时间区间为 `[valid_from, valid_to)`，拒绝重叠而允许相邻；grant/revoke/update 都走受控 procedure。
- Job 仅以 `claim_enabled` / `claim_ready_at` 投影 MySQL `SKIP LOCKED` 领取；候选集合、排序、lease、attempt 与 fencing 语义与 PostgreSQL 正式 repository 保持一致。
- `message-command.v1` 仅接受指定七字段；由 procedure 重读正式 conversation/scope 后入队，任一校验或 enqueue 失败均回滚。
- runtime 账号只获 `SELECT` 与列名 procedure 的 `EXECUTE`；直接高风险表 DML 必须失败。触发器仅作 migration/account 直写的数据库兜底，不替代权限边界。

## 非范围

- 不修改 PostgreSQL historical migrations、公司共享 MySQL、scoring、Dify、Feishu、PaaS/UAT。
- 不迁移任何 `phase2_*`、`phase3_*` 或 `mysql_poc*` 对象，也不提交 credential、数据或 secret。

## 验收与回滚

- 本机空 schema `upgrade head`、定向 MySQL、真实 PostgreSQL 回归、跨库契约与质量门禁均为真实 PASS，且没有以 skipped 作为证据。
- 验证包括同源复合 FK、role 时间线/并发/rollback、message command fail-closed、双消费者 `READ COMMITTED SKIP LOCKED`、reclaim/heartbeat/fencing/rollback 及 runtime direct-DML 拒绝。
- 回滚仅允许在本机隔离 runtime schema 中 `alembic downgrade base`；不触及 PostgreSQL 或任何共享 MySQL。

## 本地验收记录（2026-08-19）

- 空本地 schema 已从 `empty` 升级至 `0004_runtime_job_procedures`。对象清单仅包含
  `imaging_ai_*` 表、两个 projection trigger、七个受控 procedure，以及
  `imaging_ai_runtime_alembic_version`；没有 phase2/phase3/mysql_poc 对象。
- MySQL 正式 runtime 定向套件：`13 passed`。覆盖复合 FK 同源、时间区间 guard 的
  rollback、并发首写与并发更新、runtime `SELECT + EXECUTE` 正常写路径、直接 INSERT/UPDATE/DELETE
  拒绝、message-command.v1 fail-closed、两个未提交连接的 `SKIP LOCKED` claim、过期租约
  接管、fencing、终态 finish 和 rollback 后重领。
- PostgreSQL 正式 repository + MySQL formal contract：`11 passed`，没有 skip；双方均验证
  高优先级可领取 job 先于低优先级 job 被领取。
- 质量门禁：`ruff check .`、`ruff format --check`、`mypy src` 与 `git diff --check` 均通过。
- MySQL 与 PostgreSQL 的已记录实现差异仅为物理领取投影：MySQL 以
  `claim_enabled/claim_ready_at` 和 projection trigger 支持索引化 `SKIP LOCKED`；status、
  attempt、lease、候选集合及排序仍以 PostgreSQL 的正式语义为准。

# MySQL Runtime Feishu Repository 收口

状态：completed（本地隔离 MySQL 验收）

## 冻结范围

本任务只在本机隔离 MySQL 8.0 将 PostgreSQL 已落地的 TASK-011A 事实迁入
`mysql_runtime`。正式对象均以 `imaging_ai_` 为前缀；不连接公司数据库，不修改
PostgreSQL historical migrations，也不把详细设计中尚未落地的能力宣称为 parity。

## PostgreSQL Runtime 证据

* `migrations/versions/0007_task011a_feishu_inbound.py`：app/identity/chat binding、
  redacted ingress、event/message idempotency 和 `received -> command_submitted|ignored|rejected`。
* `migrations/versions/0008_task011a_feishu_outbound.py`：delivery、append-only attempt、
  状态/阶段约束、terminal replay 与单调 trigger。
* `src/database/feishu_repository.py`、`src/database/feishu_outbound_repository.py`：正式
  Repository/UoW 行为；外部飞书调用保持在事务外。
* `src/imaging_domain/feishu_outbound.py`：有限重试、平台幂等窗口及 crash 边界。

## 验收

empty -> head 只创建 `imaging_ai_*` 和 `imaging_ai_runtime_alembic_version`；runtime 仅 SELECT +
EXECUTE，高风险写入经 procedure 和 trigger gate；PG/MySQL 针对 bindings、ingress、delivery、
attempt、projection cursor、lease/fencing、rollback、timeout 和 direct-DML 形成真实测试证据。

## 未落地边界

仅迁移 PostgreSQL 当前 Runtime 已实现行为。详细设计中但 PostgreSQL 未落地的独立 Feishu
实体或规则必须单独记录，不能作为本任务完成条件。

## Core UoW 收口（2026-08-20，已验证；Feishu Goal 仍进行中）

- `0025_runtime_core_uow` 将 formal message 与 outbox 写入置于
  `SQL SECURITY DEFINER` procedure 中；`MySQLRuntimeFormalUnitOfWork` 在同一
  MySQL transaction 内组合 Feishu ingress、conversation/message、command job 和 outbox。
- `0026_runtime_command_type` 修正受控 `message-command.v1` enqueue 的事实
  `job_type` 为 PostgreSQL 正式的 `conversation.message.generate.v1`；payload
  schema version 不变。该修正同时恢复严格 UUID/hash fail-closed 校验。
- `0027_runtime_seed_cleanup` 移除仅为 migration fixture 带来不必要会话标记的
  insert trigger；runtime 账号仍只有 `SELECT + EXECUTE`，因此不能直写这些表。
- MySQL ingress replay 现在重读持久化的 terminal record，而非返回临时的
  `received` 占位记录；已用实际 callback 的 accepted/replayed PostgreSQL/MySQL
  对照验证 command 父行绑定不会丢失。
- 本地隔离 MySQL 回归：`tests/mysql_runtime` 为 `34 passed`，包括真实 runtime
  account 的 Feishu callback 成功链路，以及 callback budget timeout 后
  ingress/conversation/message/job/outbox 全量 rollback。PostgreSQL Feishu
  repository 回归与基础/Scoring/Dify/Feishu 联合回归为 `118 passed`。跨库 callback
  成功提交与 callback budget rollback 现均有真实对照。
- Lineage recovery 也已实测：`0016` 在 MySQL DDL 已部分提交、但 Alembic 版本尚未
  推进时可安全重试；`0010` 降级不会先删除被 tenant FK 依赖的复合索引。隔离库已完成
  `base -> head`，当前 head 为 `0027_runtime_seed_cleanup`。
- 正式 service 级回归进一步证明：同一 MySQL runtime account 下，inbound callback
  写出的 public outbox event 可由 `FeishuCardProjector` 消费并由
  `FeishuCardDispatcher` 完成投递。MySQL `DATETIME` 在 public-event read adapter
  中显式还原为 UTC-aware datetime，以与 PostgreSQL `timestamptz` 的正式接口对齐。

## 最终验收（2026-08-20）

- isolated lineage 已实际完成 `base -> head`，只建立 `imaging_ai_*` 对象及
  `imaging_ai_runtime_alembic_version`；当前 head 为 `0027_runtime_seed_cleanup`。
- 基础 Runtime、Scoring、Dify、Feishu PostgreSQL 回归和正式跨库契约联合清单为
  **118 passed**，无 skipped、xfail 或 failed。
- 受控 PostgreSQL profile 下 Feishu PostgreSQL 回归与 MySQL Feishu 契约为
  **58 passed**，无 skipped；覆盖 bindings、ingress、delivery、attempt、outbox
  cursor、lease/fencing、重放、rollback、timeout 与 direct-DML。
- runtime identity 对高风险 Feishu/outbox/attempt facts 的 direct
  INSERT/UPDATE/DELETE 被真实拒绝；受控 `SQL SECURITY DEFINER` procedure 路径通过。
- `ruff check .`、修改文件 `ruff format --check`、`mypy src` 和
  `git diff --check` 均通过。

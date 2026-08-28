# TASK-MYSQL8-RUNTIME-APPLICATION-TRANSACTIONS

状态：completed（本地隔离 MySQL 正式 Runtime 与真实飞书链路已复验）

## 目标

将正式 `mysql_runtime` 从 MySQL trigger / stored procedure 实现迁移到 Python
repository/service 持有的同一 UoW 事务、锁定读、条件更新与原生约束；保持当前
PostgreSQL Runtime 已落地业务语义，并且不修改 PostgreSQL historical migrations。

## 冻结边界

- 只使用本地隔离 MySQL；不连接公司 MySQL、PaaS、UAT 或生产。
- empty `base -> head` 与现有 `0002_job_claim_projection -> head` 均不得执行
  `CREATE TRIGGER` 或 `CREATE PROCEDURE`。
- 迁移前的数据库端职责不得丢失：role guard、message-command parent validation、
  job claim/lease/fencing、Scoring append-only/clearance、Dify binding/state、Feishu
  ingress/delivery/outbox/idempotency。

## 审计结论（2026-08-20）

- 当前 lineage 包含 55 个 routine/trigger 对象；调用点集中在
  `src/mysql_runtime/{repositories,core_repositories,scoring_repository,dify_turn_repository,feishu_repository}.py`。
- 所有这些写路径已由 `MySQLRuntimeFormalUnitOfWork` 的单一连接和事务边界承载，
  因而可等价迁移至 application-side locks、conditional update `rowcount` 验证、
  unique/FK/CHECK/NOT NULL 和 JSON validation，而不是拆分事务。
- Job projection 仍是 MySQL 的物理领取优化；应用层必须原子维护
  `claim_enabled/claim_ready_at`，而不能依赖 projection trigger。

## 验收

- 不存在任何 `CALL imaging_ai_*` 的正式 runtime 写路径。
- lineage 不包含 routine/trigger DDL；对旧 0002 状态升级无需创建 routine/trigger。
- Base、Scoring、Dify、Feishu、PG/MySQL contract、并发、rollback、E2E 与质量门禁真实通过。

## 本地验证记录（2026-08-20）

- 在临时本机隔离 schema 中，实际执行
  `empty -> 0002_job_claim_projection -> 0029_feishu_conv_time`，随后独立实际执行
  `empty -> 0029_feishu_conv_time`。两个结果均为 24 个 `imaging_ai_*` 表、0 routine、
  0 trigger；验证库随后已删除。
- `tests/mysql_runtime` 和三组正式 PostgreSQL/MySQL contract 为 `48 passed`；覆盖
  Base、Scoring、Dify、Feishu、lease/fencing、rollback、idempotency 与正式 MySQL
  Formal Runtime 受控 E2E。
- PostgreSQL Base/Scoring/Dify/Feishu repository 回归为 `89 passed`。
- `ruff check .`、本任务路径的 `ruff format --check`、`mypy src` 与
  `git diff --check` 均通过。全仓 `ruff format --check .` 仍仅报告工作树中既有、
  与本任务无关的 116 个未格式化文件，未对它们做机械重写。
- 以新建的本机隔离 schema `imaging_mysql_runtime_app_tx_live` 做现场复验：它从空
  schema 升级至 `0029_feishu_conv_time`，含 24 个 `imaging_ai_*` 表、0 routine、0
  trigger。只复制了受控配置父行；没有复制 conversation、message、job、ingress、turn、
  outbox 或 delivery 事实。
- 改造后的真实飞书消息在该新 schema 内形成一条成功链：ingress 为
  `command_submitted`，job 为 `succeeded`，Dify orchestration turn 为 `completed`，
  outbox 事实已生成，delivery 为 `delivered/final`，并有成功的 delivery attempt。
  这证明现场路径没有回退至 PostgreSQL 或旧的含 routine/trigger schema。
- 现场复验暴露并修复两处原先由 trigger 隐式维持的投影事实：较新 projection 到达时
  delivery 必须重新变为可领取，以及首次发送成功必须原子写入 initial reply/card/sent
  时间事实。两处均改由同一 Python UoW 事务中的条件更新维护；相关 MySQL repository
  定向测试通过。
- 本机 API `/api/v1/health/ready` 返回 HTTP 200，数据库组件为
  `mysql_runtime_available`、migration 组件为 `migration_current`；服务使用显式本地
  MySQL profile。

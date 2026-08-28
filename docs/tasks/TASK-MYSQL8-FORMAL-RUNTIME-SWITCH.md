# MySQL Formal Runtime 切换与受控端到端验证

状态：in_progress

## 目标

在本机隔离 MySQL 8.0 使用正式 `mysql_runtime` objects，运行受控
Feishu -> Python -> MySQL -> Dify -> MySQL -> Python -> Feishu 链路；不得连接
公司 MySQL 或让 PostgreSQL 参与 MySQL runtime request。

## 已审计事实

- PostgreSQL profile 继续保留用于历史回归和跨库契约。`local_mvp_mysql`、
  `local_mvp_mysql_scoring` 与 `local_mvp_mysql_dify` 只有在显式提供本地
  `mysql+aiomysql://127.0.0.1/...` URL 时才选择 MySQL；配置无效不会回退 PostgreSQL。
- `MySQLRuntimeFormalUnitOfWork` 在同一连接/事务组合 principal、conversation、job、
  ingress、Dify turn、scoring 和 outbox；独立 Feishu worker 也新增显式
  `feishu_worker_mysql_runtime` profile，复用 formal/outbound MySQL UoW。
- 本轮为 PostgreSQL parity 修正两个 MySQL-only procedure：Dify-bound job 只冻结命令
  identity，而不阻断 fenced status/lease 更新；Feishu 建会话使用 callback 的受控
  `created_at`，避免后续消息早于父会话。当前 local lineage head 为
  `0029_feishu_conv_time`，高于早期 `0027_runtime_seed_cleanup` 基线。

## 实施边界

- 新增显式 `mysql_runtime` backend 配置，必须 fail closed；不得 PostgreSQL fallback
  或单请求跨库写入。
- 扩展 MySQL UoW 复用现有正式 procedures/adapters；不重新设计 schema、业务规则或
  PostgreSQL historical migrations。
- 受控 E2E 仅用 Fake/Stub provider；真实 Dify/Feishu 仅在合法配置、Secret 和用户操作
  条件满足后验证。

## 验收

- Runtime startup/readiness 只连接本地 MySQL，并验证 `0029_feishu_conv_time`。
- 至少一条请求可在 MySQL 追溯 ingress、conversation/message、job、Dify turn、outbox、
  delivery/attempt，并证明 rollback、replay、lease/fencing、restart recovery。
- MySQL unavailable 时 readiness 不得返回 READY；相关 MySQL/PG contract 回归与质量门禁通过。

## 本轮本地验证记录（2026-08-20）

- `alembic downgrade base -> upgrade head -> current`：本机隔离 schema 从空状态升级到
  `0029_feishu_conv_time (head)`；没有连接公司 MySQL。
- MySQL runtime + cross-db contract：`50 passed`。其中永久 E2E 覆盖 FastAPI route、
  restart 后 durable job recovery、Scoring facts、Dify turn 与 Feishu inbound ->
  Dify -> outbox -> projector -> delivery；全部只查询/写入 `imaging_ai_*` 正式对象。
- PostgreSQL Dify/Feishu/Formal/API 回归及独立 Feishu worker configuration：`123 passed`。
  `ruff check .`、变更文件 `ruff format --check`、`mypy src`
  与 `git diff --check` 通过。
- 真实 Dify/Feishu 尚未运行：当前本地显式 profile 未配置所需 external provider/robot
  credentials。此项需要用户提供已获授权的本地测试 profile 或用户在测试机器人中发送
  一条消息；它不影响受控 fake/stub E2E 证据。

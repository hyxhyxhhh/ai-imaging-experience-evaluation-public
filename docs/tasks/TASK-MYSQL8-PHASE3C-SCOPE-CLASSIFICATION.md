# TASK-MYSQL8-PHASE3C Scope / classification write gate

状态：done
分支：`codex/mysql8-phase3c-scope-classification`
基线：`b5ed80535d23d8874f51517e1018616825cc8d9a`

## 目标

在独立本机 MySQL 8.0 lineage 中，以 `SQL SECURITY DEFINER` 存储过程、运行账号
`EXECUTE`-only、guard-row 锁和同表拒绝 trigger，复现 PostgreSQL 对 scope clearance、
Conversation/Message classification 的正向与反向约束。

## 非范围

- 不修改 PostgreSQL historical migrations 或 PostgreSQL runtime。
- 不迁移评分、Dify、Feishu；不连接公司共享 MySQL；不部署、push、merge 或提交。
- 不把 trigger 当作权限边界；MySQL 权限而非 session variable 是直写拒绝的安全边界。

## 契约

- 写入资源时 scope 必须 `active`、处于 `[valid_from, valid_to)` 且 clearance 不低于资源分类。
- Message 不高于 Conversation；Conversation 与 scope 不能降级到低于既有 Message/资源。
- 锁顺序固定为 scope guard、Conversation guard；scope 变更只锁 scope guard。
- runtime 不拥有 Phase 3C 业务表 DML，仅拥有 `SELECT` 与三个指定 procedure 的 `EXECUTE`。
- 1213/1205 只允许由外层、纯数据库、已幂等的事务工厂最多尝试三次；外部副作用不可重试。

## 实施记录

- 2026-08-19：MySQL 8.0 binlog 启用时，普通库级 migration 账号创建 trigger/procedure 会收到
  `1419`；本机隔离实例已用 root 临时启用 `log_bin_trust_function_creators` 后验证。公司环境需要
  DBA 明确提供等价条件或代为执行这类 migration，不能由 runtime 账号绕过。
- 2026-08-19：Alembic 的默认 version column 不接受超过 32 字符的 revision 标识，因此本 revision
  使用短 ID `0006_phase3c_scope_gate`；全新本机 schema 的 `empty -> head` 必须覆盖此约束。

## 回滚

仅在本地隔离 MySQL lineage 回退 `0006 -> 0005`；不影响 PostgreSQL 或公司共享库。

## 验证记录

- 2026-08-19：全新本机隔离 MySQL 8.0 schema `imaging_mysql_scope_poc` 完成
  `empty -> 0006_phase3c_scope_gate (head)`；该库不属于公司环境。
- 2026-08-19：`tests/mysql_poc/test_phase3c_scope_classification.py` 真实 MySQL 为
  `5 passed`，覆盖 active/有效期、正向 scope clearance、Message/Conversation 双向降级、
  rollback、双连接并发、runtime direct-DML 拒绝、migration-account trigger 兜底，以及真实
  `1205` 后使用新 session/transaction 的有限重试。
- 2026-08-19：完整本机 MySQL PoC 为 `23 passed`；真实 PostgreSQL
  `test_scope_default_deny_and_overlapping_active_authorization_are_enforced` 与
  `test_reverse_classification_updates_cannot_break_existing_resources` 为 `2 passed`。
- 2026-08-19：`ruff check .`、本次三个文件的 `ruff format --check`、`mypy src`、
  `git diff --check` 均通过；仓库全量 `ruff format --check .` 仍因本任务未触及的既有 120 个
  文件格式差异失败，未做无关批量格式化。PostgreSQL `migrations/versions/` 无 diff。

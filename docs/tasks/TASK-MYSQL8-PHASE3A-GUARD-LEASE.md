# TASK-MYSQL8-PHASE3A MySQL guard / lease / fencing

状态：done（MySQL 基础能力；不授权 Phase 3B 实现）
分支：`codex/mysql8-phase3a-guard-lease`
基线：`a11b39b16bb735864af4b4ba73e0f721f05f9115`

## 目标

在独立本机 MySQL 8.0 lineage 中实现可重用的 `(namespace, business_key)` guard lease，
以数据库 UTC 时钟、有限 lease、单调 fencing token 和条件写入替代 PostgreSQL advisory lock
的基础能力。

## 非范围

- 不修改 PostgreSQL `migrations/versions/`，不接入 PostgreSQL runtime。
- 不迁移评分、Dify、Feishu 完整 Repository，不处理 GiST/user_roles 时间区间排他约束。
- 不连接公司共享 MySQL，不部署、不提交、不 push、不 merge。

## 验收

- 同 key 双连接竞争仅一方取得有效 lease；不同 key 可并行。
- renew/release 需匹配 owner、token 与未过期 lease；断连后的过期 lease 可被接管。
- 每次接管或释放后再取得 lease 都递增 fencing token；旧 token 的条件写入、renew、release 均失败。
- MySQL 应用 session 固定 `READ COMMITTED` 与 UTC；PostgreSQL historical migration 无 diff。

## 回滚

仅在本机 MySQL PoC lineage 中从 `0004_phase3a_guard_leases` 回退到 `0003`；不影响
PostgreSQL 或公司共享库。

## 实施与验证记录

- 2026-08-19：独立 MySQL revision `0004_phase3a_guard_leases` 创建
  `imaging_ai_phase3_guard_leases`。主键为 `(lock_namespace, business_key)`；租约写入使用
  `UTC_TIMESTAMP(6)`，每次空闲/到期接管都会递增 `fencing_token`。
- 2026-08-19：本机全新隔离 MySQL 8.0.44 schema 完成 `empty -> head`，head 为
  `0004_phase3a_guard_leases`。Phase 3A 定向回归 `4 passed`，完整 MySQL PoC 回归
  `15 passed`；覆盖同 key 双连接竞争、不同 key 并行、断连后过期接管、renew/release、
  stale token 的 conditional write/renew/release 拒绝，以及 UTC/READ COMMITTED。
- 2026-08-19：`ruff check .`、`ruff format --check`、`mypy src`（84 files）和
  `git diff --check` 通过；PostgreSQL `migrations/versions/` 无 diff。
- 2026-08-19：用户明确授权后，从指定本机项目工作区原样复制受 Git 忽略的
  `.env.task003.local` 到当前 worktree；未读取、打印或修改其内容。真实 PostgreSQL
  `tests/database/test_repositories.py` 为 `10 passed`，其中 lease/fencing 定向为
  `2 passed`；既有 PostgreSQL/MySQL portable job lease/fencing contract 为 `2 passed`。
  两侧均为真实 PASS，不以 skipped 作为证据。

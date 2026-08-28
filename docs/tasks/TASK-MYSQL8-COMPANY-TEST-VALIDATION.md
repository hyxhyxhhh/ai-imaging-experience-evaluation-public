# TASK-MYSQL8 公司 MySQL 8.0 测试库基础验证

状态：completed
分支：`codex/mysql8-phase1-poc`

## 契约

- 只连接用户明确提供的公司 MySQL **测试库**；不连接生产、不开 PaaS、不做数据迁移。
- 本机 `.env.mysql8-company-test.local` 是唯一 Secret 入口，受 `.env.*` 忽略；单个公司测试
  账号同时用于连接、DDL migration（如获授权）和已覆盖的 runtime tests，不得输出、提交或复制其内容。
- 公司共享库使用独立的 `mysql_company_test` Alembic lineage；该 lineage 只创建
  `imaging_ai_phase2_tenants`、`imaging_ai_phase2_users`、`imaging_ai_phase2_jobs`、
  `imaging_ai_phase2_conversations` 和 `imaging_ai_phase2_conversation_messages`，版本表固定为
  `imaging_ai_alembic_version`。本机隔离 `mysql_poc` lineage 继续保留 Phase 1 PoC 表。
- 仅验证已完成的 tenant/user、job、Conversation/Message 及 UUID、JSON、upsert、`SKIP LOCKED`、
  lease fencing、UTC、`READ COMMITTED`。
- PostgreSQL runtime 和 `migrations/versions/` historical migrations 不变。评分、Feishu、Dify、
  advisory lock、GiST/exclusion 和 trigger 替代均不在范围。

## 验收

1. 已连接时记录版本、当前 DB、charset/collation、InnoDB、isolation、session timezone 和
   `SHOW GRANTS` 的脱敏权限结论，不记录 URL/密码。
2. 先执行 `SHOW GRANTS`；只有显式确认具备 DDL 权限时才运行 `upgrade head`。公司 profile
   强制不执行 `GRANT`/`REVOKE`，无权限时只生成 SQL，不绕过。
3. Company runtime 上 MySQL 定向测试和 PostgreSQL/MySQL portable contract 均真实 PASS；
   ruff、mypy、`git diff --check` 通过。

## 回滚

不运行 `downgrade` 或删除公司测试库对象，除非用户/DBA 另行明确授权；本任务仅可删除自己的
一次性 permission probe table。

## 单账号模式

- `MYSQL_COMPANY_TEST_APPROVED=YES` 是唯一远程测试开关；其余默认 fail closed。
- 验证脚本永远设置 `MYSQL_POC_RUNTIME_GRANT_ENABLED=0`，不要求或提升独立 migration/runtime
  账号权限。

## 本机最小 lineage 预验证（2026-08-19）

- 仅在隔离 MySQL 8.0.44 的 `imaging_ai_company_lineage_verify` schema 执行
  `empty -> upgrade head`；未连接公司库，未执行公司 DDL/DML。
- `0001_company_phase2_minimal (head)` 成功；生成 5 张业务表及
  `imaging_ai_alembic_version`。所有表为 `InnoDB` / `utf8mb4` /
  `utf8mb4_0900_ai_ci`，外键、检查约束、唯一约束与 claim/page/owner 索引均已只读核验。
- `tests/mysql_poc/test_phase2_repositories.py` 通过，覆盖 UTC session、READ COMMITTED、
  UUID、JSON、upsert、双消费者 `SKIP LOCKED`、租约回收与 fencing、Conversation/Message CRUD。

## 公司共享测试库验证（2026-08-19）

- 执行前只读 preflight：共享库有 64 张既有表；5 张项目业务表与
  `imaging_ai_alembic_version` 都不存在，随后才开始 migration。
- 仅运行 `mysql_company_test` 的 `upgrade head`，结果为
  `0001_company_phase2_minimal (head)`；未运行 downgrade/base，未执行 GRANT/REVOKE，未修改、
  删除或重命名既有共享表。
- postflight 只读确认 5 张项目业务表为 `InnoDB` / `utf8mb4` /
  `utf8mb4_0900_ai_ci`，有 6 个外键、13 个不同索引，且项目版本表记录目标 revision。
- 公司 MySQL Repository 回归 `7 passed`；应用 SQLAlchemy session 的测试实际断言
  `READ-COMMITTED` 与 `time_zone='+00:00'`。

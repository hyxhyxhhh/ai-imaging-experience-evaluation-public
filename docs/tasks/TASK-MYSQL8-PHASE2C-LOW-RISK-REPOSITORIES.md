# TASK-MYSQL8-PHASE2C MySQL 8.0 低风险 Repository 续迁移

状态：done
分支：`codex/mysql8-phase1-poc`
前置：`TASK-MYSQL8-PHASE1-POC.md`、`TASK-MYSQL8-PHASE2-REPOSITORIES.md`、`TASK-MYSQL8-PHASE2B-DUAL-RUN.md`

## 目标

在独立、仅本机回环的 MySQL 8.0 PoC lineage 中补齐 Conversation/Message 的普通 CRUD
适配，并以同一组行为契约在受控 PostgreSQL 与 MySQL 上真实执行。PostgreSQL 原有
runtime、models 和 historical migrations 保持不变，默认 profile 不连接 MySQL。

## 范围

- MySQL 独立 Alembic revision 增加 tenant-scoped Conversation 和 Message 表；调用方显式
  传入的 allowed scope ids 继续作为收窄 predicate。UUID 使用 `BINARY(16)`，JSON 使用
  MySQL JSON 与 object check，时间由 MySQL UTC 时钟生成。
- 仅实现 Conversation/Message 的创建、读取、列表、乐观重命名/归档、追加消息及稳定分页。
- 访问条件保持 tenant、owner（适用处）和显式 allowed scope 收窄；MySQL 无
  `UPDATE ... RETURNING` 时使用受同事务行锁保护的写后读取。
- 评分、Feishu、Dify 的 Repository 逐项梳理，只迁移不依赖 trigger、advisory lock 或
  排他约束的独立部分；无法与这些不变量分离的实现不在本任务机械复制。

## 非范围

- 不修改 `migrations/versions/` 下任何 PostgreSQL revision，不将 MySQL 接入生产 Unit of
  Work、默认 profile、公司 UAT/生产或 PaaS。
- 不实现 PostgreSQL advisory lock、GiST/排他约束、PL/pgSQL trigger 的 MySQL 替代。
- 不做数据迁移、提交、push 或 merge。

## 验收与回滚

- 同一 portable contract 在真实 PostgreSQL 与本机 MySQL 8.0 上均 PASS，且不以 skipped
  作为证据；各数据库各自定向回归也必须 PASS。
- 运行 ruff、mypy 和 `git diff --check`；记录命令和结果。
- 回滚仅为 MySQL 独立 lineage `head -> 0002`；不影响 PostgreSQL schema 或数据。

## 高风险梳理门禁

- advisory lock：保护单 worker/同一业务聚合的串行选择与可重算快照，不以 MySQL named
  lock 机械替换；候选方案为具 TTL/fencing 的业务锁表，须先冻结失败恢复语义。
- GiST/时间区间排他：保护 role/scope 有效期不重叠；候选方案为事务内范围锁定加冲突查询，
  或重塑为离散有效期事实，须经并发与隔离级别设计评审。
- PL/pgSQL trigger：保护 scope clearance、Conversation/Message 分类、评分事实不可变、
  Dify/Feishu 状态绑定等跨表不变量；候选方案是 MySQL trigger/存储过程或受事务服务层，
  每项均需要反向 UPDATE 对抗测试后才可迁移。

## 实施记录

- 2026-08-19：冻结本契约；确认工作区、分支与 PostgreSQL historical migration 隔离。
- 2026-08-19：新增独立 MySQL revision `0003_phase2_conversation_subset`；`empty -> head`
  与 `head -> base -> head` 均经 `scripts/run_mysql8_phase1_poc.py` 真实执行。该 revision
  未接入默认 runtime，也不改 PostgreSQL models 或 Alembic lineage。
- 2026-08-19：Conversation/Message 适配覆盖创建、owner/scope 收窄读取、稳定分页、乐观
  重命名/归档、追加消息、JSON content 与 UTC 时间；MySQL 的写后读取替代 PostgreSQL
  `RETURNING`。scope clearance 的有效期/反向分类完整性仍由 PostgreSQL trigger 保护，
  不宣称本切片已经迁移它。
- 2026-08-19：真实证据：受控 PostgreSQL `tests/database/test_repositories.py` 与 portable
  contract 共 `12 passed`；MySQL `tests/mysql_poc/test_phase2_repositories.py` `7 passed`，
  独立完整 MySQL suite `11 passed`；同一 portable contract 的两个 PostgreSQL/MySQL 测试
  `2 passed`，无 skipped。`ruff check .`、`mypy src`（83 files）和
  `git diff --check` 均通过；`migrations/versions` 无 diff。
- 2026-08-19：评分 repository 的 source/rule/measurement/result/evidence 是 immutable
  facts，受 `0003_task005b_scoring_slice` trigger 保护；Dify turn 的 provider conversation、
  状态机、message/job/result binding 与 advisory xact lock 受 `0005/0006` triggers 保护；
  Feishu delivery 的 stage/projection/terminal 单调性受 `0008` trigger 保护。因此三者目前
  没有可独立迁移而不削弱既有不变量的 CRUD 子集，留作 Phase 3 设计评审输入。

# TASK-MYSQL8-RUNTIME-SCORING 正式 Scoring Repository 收口

状态：in_progress

## 目标

在本地隔离 MySQL 8.0 的 `mysql_runtime` lineage 中，交付与 PostgreSQL 当前正式
`SqlAlchemyScoringRepository` 已落地行为相同的 scoring facts schema、受控写入路径、
Repository 与真实双库契约证据。

## 冻结范围

- 正式对象只使用 `imaging_ai_scoring_sources`、`imaging_ai_scoring_rules`、
  `imaging_ai_scoring_measurements`、`imaging_ai_scoring_results` 和
  `imaging_ai_scoring_evidence`，以及必要 procedure/trigger/index。
- PostgreSQL migration `0003_task005b_scoring_slice`、`0004_task005b_scoring_hardening`、
  当前正式 model/repository/test 是表、字段、不可变、idempotency、scope/clearance 与
  rollback 语义的实现事实源。
- runtime 账号只具备 SELECT + 指定 procedure EXECUTE；facts 的直接 DML 必须失败。
- 不连接公司 MySQL；不改 PostgreSQL historical migrations；不进入 Dify/Feishu/PaaS/UAT；
  不 push/merge。

## 已冻结的后续能力缺口

详细设计有人工更正通过 `supersedes_id` 链接旧 ScoreResult 的要求，但当前 PostgreSQL
`scoring_results` migration 和 `SqlAlchemyScoringRepository` 没有 `supersedes_result_id` 或
对应 API。该字段不属于本阶段 PostgreSQL/MySQL parity；不得在 MySQL 擅自添加或标记为已实现。
后续必须先获得 PostgreSQL 正式 Runtime 语义扩展授权。

## 验收

- empty → head 仅创建 `imaging_ai_*` 和 `imaging_ai_runtime_alembic_version`；
- source/rule/measurement/result/evidence 的 FK、tenant/scope/owner/classification、JSON/UUID/UTC、
  append-only、idempotency、rollback、权限边界和并发均有本机真实测试；
- PostgreSQL scoring 回归、MySQL scoring 回归、正式 cross-db contract 无 skipped；
- ruff、format、mypy、diff check 通过。

## 本地验收记录（2026-08-19）

- 独立 MySQL lineage 已在新建的本地隔离空库从 empty 升级至
  `0005_runtime_scoring_facts`。表清单只含已有基础 `imaging_ai_*`、五张
  `imaging_ai_scoring_*` facts 表和 `imaging_ai_runtime_alembic_version`；没有 phase2、phase3
  或 mysql_poc 对象。
- 受控写入口为 `imaging_ai_seed_scoring_facts`、
  `imaging_ai_append_scoring_result`（`SQL SECURITY DEFINER`）。五张 facts 表各有
  INSERT/UPDATE/DELETE gate；scope clearance 降级 trigger 反查 scoring source/result。
- runtime 真实权限测试：runtime 账号通过 SELECT + EXECUTE 完成 source/rule/measurement/
  result/evidence 写入和读取；对五张表的直接 INSERT、UPDATE、DELETE 均被真实拒绝。
  migration 身份的 facts 直写亦被 trigger 拒绝。
- MySQL scoring 定向测试：`4 passed`；基础 runtime 回归：`13 passed`。覆盖 source seed、
  authority context、结果/evidence、重复幂等、并发 winner、rollback、tenant boundary、JSON、
  UUID、UTC、append-only、scope reverse-clearance 与 runtime direct-DML。
- PostgreSQL scoring 回归、MySQL scoring 与正式 cross-db contract 最终联跑：`21 passed`，
  无 skipped；正式 cross-db contract 对照 PostgreSQL 与 MySQL 的 source、rule、measurement、
  score result、evidence 计算输出和 provenance locator。
- 质量门禁：`ruff check .`、相关文件 `ruff format --check`、`mypy src`、`git diff --check`
  均通过；PostgreSQL historical migrations 的 diff 为空。

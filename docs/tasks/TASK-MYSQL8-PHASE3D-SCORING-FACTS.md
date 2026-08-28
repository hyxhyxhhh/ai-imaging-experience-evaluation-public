# TASK-MYSQL8-PHASE3D Scoring immutable facts PoC

状态：in_progress

## 冻结范围

PostgreSQL 实际模型是五类 facts：`scoring_sources`（已批准来源及 scope/classification）、
`scoring_rules`（规则版本/DSL）、`scoring_measurements`（测量事实）、`scoring_results`
（幂等计算结果）和 `scoring_evidence`（结果到来源/规则/测量的可追溯证据）。

PostgreSQL 的 `reject_scoring_fact_mutation` 对五表 `UPDATE/DELETE` 拒绝；来源与结果还经
scope-clearance trigger 保护，scope 降级 trigger 反查来源和结果。Repository 另验证 approved
source/rule/result 的确定性 binding 和 idempotency。

MySQL PoC 以五张隔离事实表和一个 append-bundle procedure 表达：runtime 无这五表 DML，仅
有 `SELECT + EXECUTE`；每个表拒绝 trigger 防误写；procedure 锁 Phase 3C scope guard 并校验
active/有效期/clearance，所有五类事实在同一事务追加。更正必须以新的 result/source/rule/
measurement/evidence bundle 追加，并由 `supersedes_result_id` 指向旧结果。

非范围：完整 scoring Repository、评分 DSL 复算、Dify、Feishu、公司 MySQL、PaaS。

## 验证记录

- 本机隔离 MySQL lineage 已升级至 `0007_phase3c_scoring_facts`；定向 scoring PoC 为
  `3 passed`，完整 MySQL PoC 为 `26 passed`。覆盖 append、更正追加、重复唯一键拒绝、
  runtime direct-DML 权限拒绝、migration-account trigger 兜底、非法 scope clearance 和 rollback。
- `ruff check .`、本次文件 `ruff format --check`、`mypy src`、`git diff --check` 通过。
- 受 Git ignore 保护的受控 Excel fixture 经用户确认后，从标准本机 controlled-source 路径原样复制
  到本 worktree；未读取、输出或提交文件内容。PostgreSQL scoring 真实回归为 `9 passed`，batch
  validation 为 `4 passed`，覆盖 source/rule/measurement/result/evidence、幂等 winner、冲突拒绝、
  scope 反向降级和 source/rule/measurement/result/evidence 五表的真实 `UPDATE`/`DELETE`
  trigger 拒绝。
- PostgreSQL 与 MySQL 都是非 skipped 的真实数据库 PASS。完整仓库 `ruff check .` 与 `mypy src`
  通过；当前 PostgreSQL scoring 测试文件的 `ruff format --check` 仍会报告同文件既有格式基线差异，
  未对无关历史测试代码做批量格式化。

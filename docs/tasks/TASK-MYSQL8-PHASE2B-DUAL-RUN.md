# TASK-MYSQL8-PHASE2B-DUAL-RUN 双跑证据与低风险 Repository 扩展

状态：done（低风险 job 扩展与双跑证据；不授权 Phase 3）
日期：2026-08-19

## 冻结契约

- 目标：恢复当前机器受控 PostgreSQL integration profile，并为同一组可移植 repository 测试取得 PostgreSQL 与 MySQL 真实 PASS；在不触及高风险功能的前提下扩展低风险 adapter。
- 范围：本地回环 PostgreSQL 16 profile 定位/恢复、同构 tenant/user/job 及后续普通 CRUD MySQL tests、MySQL 独立 Alembic lineage。
- 非范围：任何公司数据库、UAT/生产、PaaS、数据迁移、advisory lock、GiST/排他约束、PL/pgSQL trigger 实现。
- PostgreSQL 边界：所有 `migrations/versions/` 保持不变；仅使用现有受控 local profile 运行既有 integration tests。
- 双跑定义：同一 portable fixture 和断言必须在本机 PostgreSQL 和本机 MySQL 中均实际执行并 PASS；skip、mock 或历史记录不构成证据。
- 回滚：移除 MySQL opt-in 环境变量或停止 TEMP 隔离服务；不会变更 PostgreSQL schema。

## 实施结果

- 已安全定位另一个受控 Codex worktree 内的 TASK-003 local profile；只读取变量到当前进程，不复制、不写入、不显示 Secret。PostgreSQL 16 仅监听本机回环。
- 新增同一 portable contract：同一测试函数在真实 PostgreSQL 与 MySQL 中验证 owner-filtered queued-job 的 idempotent replay 和 claim。
- MySQL job adapter 已补齐低风险部分：owner JSON-path filter、expired/exhausted claim fence、heartbeat fencing、finish fencing；全部使用 tenant 条件、数据库 UTC 与 `READ COMMITTED`。
- 普通 Conversation CRUD 仍未迁移：现有实现依赖 permission scope/classification trigger 的正向和反向不变量，脱离 trigger 不是普通 CRUD。
- 评分、Feishu、Dify CRUD 仍未迁移：它们分别依赖结果事实链、投影/交付事实及相关 trigger/外键约束；在未冻结替代不变量前不降级为“低风险”。

## 真实双跑证据

| 命令 | 退出码 | 结果 |
|---|---:|---|
| portable PostgreSQL + MySQL contract | 0 | `1 passed`：同一测试函数实际连接 PostgreSQL 16 与 MySQL 8.0，验证 owner JSON、idempotent replay 和 `SKIP LOCKED` claim。 |
| `pytest tests/database/test_repositories.py -q`（受控 PG profile） | 0 | PostgreSQL 16：`10 passed`，包含 idempotency、`SKIP LOCKED`、lease reclaim 和 database-clock 对抗。 |
| `python scripts/run_mysql8_phase1_poc.py` | 0 | MySQL 8.0.44：empty→head、head→base→head，`10 passed`，包含 UUID/JSON/upsert/双 consumer/owner JSON/heartbeat/finish/exhaustion。 |
| `ruff check .` / `mypy src` / `git diff --check` | 0 | All checks passed；83 source files no issues；无 whitespace error。 |

## 高风险建议与后续门禁

- advisory lock：禁止直接替换为 MySQL `GET_LOCK`；先确定连接丢失、进程重启、lease 和多 worker 行为，再评估 transaction lock-table 的恢复语义。
- GiST/时间区间排他：不得用普通 unique index 替代；需先批准 `user_roles` 的区间模型与串行化/离散化策略，并以并发重叠攻击测试验收。
- PL/pgSQL trigger：逐条列出 scope/classification、Dify、Feishu 的正向/反向不变量和错误码，再决定 MySQL trigger/procedure 或应用事务实现；未完成前不能迁移相关 CRUD。
- Phase 3：尚未满足。触发器/排他/advisory 三类设计未冻结，Conversation/评分/Feishu/Dify 未有安全替代，也没有完整 MySQL schema 或数据迁移演练。
- 公司 UAT：尚未满足。当前只具备本机回环技术证据；仍缺用户批准的 UAT 网络与最小权限账号、DBA schema/account/backup 约束、正式 lineage 范围和无数据迁移的验证计划。

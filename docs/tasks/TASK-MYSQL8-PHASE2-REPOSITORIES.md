# TASK-MYSQL8-PHASE2-REPOSITORIES 受控 Repository 迁移

状态：done（受控低风险子集；不授权 Phase 3）
日期：2026-08-19

## 冻结契约

- 目标：基于 Phase 1 的隔离实例，新增一组不接入默认应用的 MySQL tenant/user/job repository，实现低风险 UUID、JSON、upsert、普通 CRUD、数据库 UTC 与 `SKIP LOCKED` 实证。
- 范围：独立 `mysql_poc/` lineage 的新 revision、MySQL-only mappings/session/repositories、真实 MySQL 定向测试，以及 PostgreSQL 专属调用 inventory。
- 非范围：生产 profile、公司 UAT/生产、数据迁移、PaaS、advisory lock、GiST/排他约束、PL/pgSQL trigger、Conversation/评分/飞书/Dify repository 的移植。
- PostgreSQL 边界：不得修改 `migrations/versions/`，不得修改 PostgreSQL models/repositories 语义；既有 PostgreSQL 测试保留。
- 批次完成条件：MySQL 真实定向测试、PostgreSQL 既有定向回归、ruff、mypy、`git diff --check` 均通过。默认 profile 必须继续零 MySQL 连接。
- 回滚：不设置 `MYSQL_POC_*`；删除/停用 `mysql_poc` 受控路径即可，现有 PostgreSQL 路径不变。

## PostgreSQL 专属调用清单（冻结）

| 类别 | 位置/主要 consumers | Phase 2 决策 |
|---|---|---|
| `RETURNING` | `src/database/repositories.py` conversation/job；部分后续 repository | 低风险 job 子集改为 locked DML + 同事务主键 SELECT；其余不改。 |
| `ON CONFLICT` | repository/后续写入路径 | MySQL 子集以 `ON DUPLICATE KEY UPDATE` 做幂等 no-op upsert 后读取验证。 |
| advisory lock | TASK-011D worker gate、测试 | 不迁移；后续比较 `GET_LOCK` 的连接绑定缺陷与 lock-table 语义。 |
| JSONB / JSON operators | `models.py`、jobs owner filter、scoring/Feishu/Dify | 只迁移 JSON object 存储；JSON path 查询留待逐语句评估。 |
| `PGUUID` | 全部 PostgreSQL mappings/migrations | MySQL 子集使用既验 `BINARY(16)` decorator；不改变 PG model。 |
| `SKIP LOCKED` | `SqlAlchemyJobRepository.claim_next` | 迁移 Job 子集并固定 `READ COMMITTED`，增加双消费者真实回归。 |
| PG 时间函数/interval | conversation/job repository | 子集使用 `UTC_TIMESTAMP(6)`、MySQL date arithmetic；需以真实测试证明。 |
| trigger | scope/classification、Dify/Feishu 等 migration | 不迁移；需独立业务语义批准。 |
| GiST/exclusion | `user_roles` effective range | 不迁移；需锁/数据模型方案和并发对抗测试。 |

## 已知高风险门禁

Phase 2 不得把 MySQL adapter 注入正式 Unit of Work、API 或 worker；必须先完成每个表族 migration/repository/权限/并发/rollback 证明。MySQL `READ COMMITTED` 为 job consumer 必选设置，不能依赖服务器默认隔离级别。

## 实施结果

- 新增独立 `0002_phase2_repository_subset`：tenant、user、queued job 表及 matching claim index；未修改任何 `migrations/versions/` PostgreSQL historical migration。
- `MySQLPhase2TenantRepository` 已迁移 tenant/user active scoped read；UUID 继续以 `BINARY(16)` 映射，MySQL `DATETIME` 回读在 adapter 中显式规范化为 UTC aware value。
- `MySQLPhase2JobRepository` 已迁移 enqueue idempotency upsert 和 queued-job claim。upsert 使用 `ON DUPLICATE KEY UPDATE` no-op 后按 idempotency key 锁内读取并验证完整 fingerprint；冲突返回原有稳定错误。
- claim 固定 `READ COMMITTED`，用 `FOR UPDATE SKIP LOCKED` 选一条 queued job，再在同一事务锁内 UPDATE 并 `refresh`。此 refresh 是 MySQL 对 PostgreSQL `UPDATE ... RETURNING` 的受限替代；不读未受 tenant 约束的行。
- 过期 lease reclaim、heartbeat、finish、owner JSON-path filter、Conversation/Score/Feishu/Dify repositories 没有迁移，防止把 fencing 或 JSON 语义误标记为低风险。
- 两个 MySQL migration 实现细节已用真实 rollback 发现并修复：CHECK 名必须 database-unique；FK 可能使用 claim index，downgrade 必须直接 drop owning table，而非先 drop index。

## 验证证据

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run --frozen python scripts/run_mysql8_phase1_poc.py` | 0 | MySQL 8.0.44 empty→head、head→base→head；`8 passed`，包括 Phase 1 与 Phase 2。 |
| `uv run --frozen pytest tests/mysql_poc/test_phase2_repositories.py -q` | 0 | `4 passed`：CRUD/tenant scope/UTC、upsert/replay/conflict、双消费者 claim、forced isolation。 |
| `uv run --frozen pytest tests/database/test_repositories.py -q` | 0 | 本机无受控 PostgreSQL profile，既有 PostgreSQL 集成用例 `10 skipped`；未改测试或替换为 MySQL。 |
| `uv run --frozen ruff check .` | 0 | All checks passed。 |
| `uv run --frozen mypy src` | 0 | 83 source files，no issues。 |
| `git diff --check` | 0 | 无 whitespace error。 |

## Phase 3 前的开放门禁

- advisory lock：不要用 `GET_LOCK` 直接替换 transaction advisory lock（连接绑定且断连语义不同）；先冻结 worker exclusivity/lease 恢复语义，比较 lock-table + unique row 的事务和故障恢复设计。
- GiST/排他约束：`user_roles` 的有效时间范围重叠不能机械翻译；先决定是否保留区间模型，再用锁定范围、serialized writer 或离散有效期模型，并增加并发反例。
- trigger：scope/classification、Dify 和 Feishu trigger 依赖 PostgreSQL 异常、函数、安全上下文；逐条冻结不变量和反向更新攻击用例后，再决定 MySQL trigger/procedure 或 repository transaction enforcement。
- 公司 UAT：尚不具备执行条件。缺少用户批准的 UAT DB/网络/账号、DBA 创建 schema/账户和备份窗口确认；且当前 MySQL lineage 只覆盖受控子集，未完成正式 schema 或数据迁移演练。

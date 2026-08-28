# TASK-MYSQL8-PHASE1-POC MySQL 8.0 第一阶段适配 PoC

状态：done（仅本机隔离实证；不授权正式迁移）
日期：2026-08-19

## 冻结契约

- 目标：在不改动 PostgreSQL runtime、历史 migration 或默认 profile 的前提下，验证 MySQL 8.0 的 SQLAlchemy 2 Async 最小可运行边界。
- 范围：独立 `mysql_poc/` Alembic 链、`src/mysql_poc/` 映射、受控本机 MySQL 8.0、真实 integration test 与运行脚本。
- 非范围：生产切换、数据迁移、PaaS、公司 UAT/生产、Dify/TranAI、完整 repository 移植或业务规则变更。
- 影响面：只新增可选 `aiomysql`/`cryptography` 依赖和 PoC 目录；`migrations/versions/` PostgreSQL 历史完全未修改。
- 回滚：不设置 `MYSQL_POC_*` 即零连接；停止并删除系统临时目录中的隔离实例即可，不影响 PostgreSQL。

## 本机隔离与账户

- 使用 MySQL Community Server 8.0.44 ZIP，数据目录在系统 TEMP 下，回环监听 `127.0.0.1:33307`；未连接公司环境。
- migration owner 与 runtime 使用两个不同本地 MySQL 用户；密码只写入 Git 忽略的 `.env.mysql8-poc.local`，没有记录或显示。
- migration owner 在 `imaging_mysql_poc` 有 DDL；head revision 只向 runtime 授予该库的 `SELECT, INSERT, UPDATE, DELETE`。真实 runtime DDL 被拒绝。

## 通过的实证

- `mysql+aiomysql` + SQLAlchemy 2 Async 连接、`BINARY(16)` UUID round-trip、MySQL `JSON` 与 `JSON_TYPE(payload) = 'OBJECT'` CHECK 均通过。
- 两个并发事务在 `READ COMMITTED` 下以 `SELECT ... FOR UPDATE SKIP LOCKED` 各领取不同 job；claim 索引与排序一致。默认 InnoDB `REPEATABLE READ` 曾产生 next-key 锁导致第二个消费者取不到 row，故正式迁移必须明确隔离级别并做并发压测。
- `INSERT ... ON DUPLICATE KEY UPDATE` 通过；没有使用 PostgreSQL `RETURNING`，采用“原子 DML 后同一事务有界 SELECT 权威行”。
- Session 时区为 `+00:00`，用 `UTC_TIMESTAMP(6)` 取数据库 UTC 时钟；MySQL `DATETIME` 本身无时区元数据，运行时需统一规范化为 UTC。
- 独立 Alembic 链完成 empty→head 以及 head→base→head，revision 为 `0001_mysql8_poc_baseline`。

## 不可直接等价的 PostgreSQL 能力和迁移风险

| PostgreSQL 能力 | MySQL 8.0 PoC 结论 | 风险/正式措施 |
|---|---|---|
| `JSONB` | `JSON` + `JSON_TYPE` CHECK 可做最小形状约束 | JSON path、索引与查询计划必须逐字段重写和压测。 |
| `uuid` / `PGUUID` | `BINARY(16)` `TypeDecorator` 可稳定映射 | 所有 FK、cursor、日志/导出与已有 text UUID 接口需统一编码。 |
| `ON CONFLICT` | `ON DUPLICATE KEY UPDATE` 可用 | 冲突目标、`excluded` 语义和受影响行数不同，逐语句改写。 |
| `RETURNING` | 无通用等价 | 改成 DML + 同事务、按主键/租户受限 SELECT；检查并发语义。 |
| advisory lock | 无直接事务级等价 | 可实验 `GET_LOCK`（连接绑定）或以 lock table/唯一行替代；TASK-011D 单 worker 门禁不能直接迁移。 |
| GiST / exclusion constraint | 无等价 | `user_roles` 时间区间重叠需交易级 locking + trigger/procedure 或重塑为离散区间；高风险。 |
| PL/pgSQL trigger | MySQL trigger 语法与错误/权限模型不同 | scope/密级双向完整性 trigger 要逐个重写、对抗测试和审计；高风险。 |

## 验证证据

| 命令 | 结果 |
|---|---|
| `uv sync --frozen` | 0 |
| `uv run --frozen python scripts/bootstrap_mysql8_phase1_poc.py` | 0，本机隔离 instance/双账户创建 |
| `uv run --frozen python scripts/run_mysql8_phase1_poc.py` | 0，empty→head、head→base→head，`4 passed` |
| `uv run --frozen ruff check .` | 0，All checks passed |
| `uv run --frozen mypy src` | 0，81 source files，no issues |
| `uv run --frozen pytest tests/mysql_poc -q` | 0，默认无 opt-in profile 时 `4 skipped`，证明默认路径零 MySQL 连接 |

## 正式迁移建议

不建议立即全量切换。建议继续一个受控的“设计与 repository 迁移”阶段：先冻结跨方言 persistence abstraction，逐个替换 PostgreSQL-only SQL/类型/触发器/排他约束/advisory lock，并为每条高风险规则增加 MySQL 真实并发与迁移回滚测试；在公司 MySQL 测试账号下完成 least-privilege、备份恢复、性能和数据迁移演练后再评估切换。

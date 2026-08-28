# TASK-001 Python/FastAPI 根工程与知识行为冻结

状态：done
实施者：Codex  
审查：独立 Codex review 任务  
关联里程碑：M0

## 背景与目标

在不破坏已完成 Demo 的前提下补齐可运行、可测试、可迁移的 Python/FastAPI 根工程门禁，并在迁移前从 `knowledge_research` clean HEAD 冻结公开 JSON 契约、fixture 和检索行为，使后续 Python 重实现有可比较基线。

当前仓库已经具备 Python/FastAPI/uv 和大量 Demo 代码；本任务只补缺，不为还原早期骨架删除、重写或降级现有实现。

## 范围

- 核对并保留现有 `.python-version`、`pyproject.toml`、`uv.lock`、FastAPI app、包发现和测试基线；
- 建立 Ruff、pytest、mypy 的最小 GitHub Actions CI skeleton，使用 Python 3.12 与冻结 uv 依赖；
- 建立说明性的 `migrations/` 占位边界，不创建 Alembic 配置、虚假 migration 或数据库依赖；
- 只从 `knowledge_research` clean HEAD 读取并冻结源 commit/tree、包清单、公开命令、source hash、公开 JSON 契约、代表性 fixture 和可复现性结果；
- 建立确定性基线生成器和 Python 侧回归，验证字段、枚举、默认值、关键 JSON 形状及生产依赖隔离；
- 同步根 README、MASTER PLAN、第三方参考说明和本任务证据。

## 非范围

- 不迁移或重写知识核心实现，不让 `knowledge_research` 成为 Python 生产依赖；
- 不进入 TASK-002 contracts v1、TASK-003 PostgreSQL/Alembic、正式评分、Web 重构或真实 Dify/TranAI；
- 不删除、重写或降级既有 Demo 代码；
- 不修改 `knowledge_research/` 的跟踪文件，也不把其两处用户既有修改纳入基线；
- 不补造缺失的原项目 `fixtures/` 或 `scripts/eval_regression.py`，不把不可重复测试写成通过。

## 输入与依赖

- TASK-000 已经独立复审通过并标记 `done`；本任务从 `main@1157c20` 创建 `codex/task-001`；
- Python 3.12.6、uv 0.11.32、Node 22.23.1、pnpm 11.16.0；
- 现有 Python 锁文件与本机官方 uv 安装；不读取 `.env`，不调用真实外部服务；
- `knowledge_research` clean HEAD：`59b8b513bb40909e214b2f47758d99336dcaca7b`，分支 `main`，tree `f0985f9cc36b20c398345965dcb69017a7168048`；
- 嵌套工作区开始时保留两条用户 `.M`：`docs/CLI命令说明.md` 与 `docs/feishu-wiki-数据构建检索测试报告.md`。基线源读取统一使用 `git show HEAD:<path>`。

## 需要修改的模块

- `.github/workflows/`、说明性 `migrations/` 占位；
- `scripts/` 中的 clean-HEAD 基线生成器；
- `tests/baseline/`、`tests/knowledge_reference/` 与 `tests/fixtures/knowledge_reference/`；
- `docs/third_party/`、根 README、MASTER PLAN 与本任务文件。

## 契约/数据/状态影响

补齐技术与 CI 门禁，冻结外部只读参考的开发期行为快照；不改变运行时业务 API、Schema、数据库或状态机，不创建生产数据库表。

## 验收条件

- [x] `.python-version`、`pyproject.toml`、`uv.lock`、包发现和既有 FastAPI/health 测试保持一致；
- [x] CI skeleton 使用 Python 3.12，顺序执行 frozen sync、Ruff、pytest、mypy，无凭据、真实网络、`continue-on-error` 或跳过门禁；
- [x] `migrations/` 仅说明 TASK-003 所有权，无 Alembic/SQLAlchemy 伪实现；
- [x] TypeScript 参考基线包含不可变 clean commit/tree、Node/pnpm、包清单、公开命令、source hash、契约与代表性 JSON 输出；ambient checkout branch 不进入生成物；
- [x] 基线生成两次 byte-identical，Python 回归验证字段、枚举、默认值和关键形状；
- [x] 可重复、未运行和不可重复的 TypeScript 测试分别如实记录；
- [x] Python 生产代码不 import `knowledge_research`，基线不含真实资料、密钥、个人路径或用户工作区修改；
- [x] 全部指定 Python 门禁通过，`knowledge_research` 前后状态与文件指纹完全一致；
- [x] 实现和验证证据已完成，任务状态仅推进到 `review`；
- [x] 独立 Codex review 无未解决 P0/P1。

## 必测用例

- frozen 依赖同步、FastAPI app 导入、health 200、配置缺失脱敏等既有回归；
- CI 命令和失败策略结构检查；
- clean HEAD source hash、SourceSpec/SearchInput/RetrievalPlan/RetrievalResult/KnowledgeStatus 字段与枚举；
- map/lookup/read/explore 默认 strategy、entryLayer、budget、planVersion 代表性快照；
- 基线生成重复执行和哈希比较；
- 生产 Python import 隔离、敏感内容与个人路径扫描；
- 缺失原项目 fixture/script 的准确失败证据，以及不依赖缺失输入的定向 TypeScript 测试；
- Windows 路径与 UTF-8 中文文件名不破坏测试发现。

## 风险与回滚

- uv/依赖下载受公司网络限制：保留明确错误和离线安装输入，不改用未批准包源。
- 参考工程缺少已被测试引用的 `fixtures/` 和 `scripts/eval_regression.py`：只冻结 clean HEAD 中可审计内容，不补造真实结果，并把完整回归标记为不可重复。
- 嵌套工作树已有用户修改：使用 Git object database 读取 clean HEAD，并以前后 porcelain/文件 SHA-256 双重校验保护。
- 回滚：按本任务三个提交逆序撤销 CI/占位、测试 fixture/生成器和文档；不改动现有 Demo 或参考工程事实。

## 实施记录

- 2026-08-06：确认 TASK-000 已独立复审通过；本地 `main` 以 `--ff-only` 快进到 `1157c20` 后创建 `codex/task-001`，根工作树干净。
- 2026-08-06：完整读取治理基线、TASK-001 及正式详细设计第 2—3、8.5—8.9、12、17—18、20.2—20.3、22.1—22.4 节。
- 2026-08-06：盘点确认 Python/FastAPI/uv/Ruff/pytest/mypy 与锁文件已存在；`.github/`、受控 migrations 占位和完整 knowledge reference 基线仍缺失。现有 Demo 保留不动。
- 2026-08-06：记录嵌套仓库 clean HEAD、tree、91 个跟踪文件及两处用户 `.M` 的状态和文件指纹；未读取 remote URL，也未读取用户修改作为基线源。
- 2026-08-06：提交 `a4af5d2` 建立 Python 3.12 frozen CI skeleton、项目基线门禁和仅说明 TASK-003 所有权的 `migrations/` 占位；未新增数据库依赖或运行时实现。
- 2026-08-06：提交 `14084ad` 建立 Git object database 生成器、三个 synthetic JSON 快照及 6 项 Python 知识参考回归；相同 clean commit 连续生成结果逐字节一致。
- 2026-08-06：在根仓库 `tmp/` 的 clean Git archive 中审计 TypeScript 参考工程。pnpm 11 与旧锁文件不兼容；pnpm 8 正常安装被原生构建环境阻塞。`--ignore-scripts` 隔离环境仅用于 build 和不依赖原生模块的定向测试，随后已删除。
- 2026-08-06：全量 Python 门禁通过，嵌套仓库 HEAD、两条 porcelain 状态、文件长度与 SHA-256 均与开始时一致；未读取 `.env`，未访问真实 Provider，未改动 TASK-002、运行时代码或 Dify。
- 2026-08-06：独立 Review `1157c20..2d51e7b` 发现两个 P1、一个 P2：CI 依赖被忽略的本机仓库、快照由 Python 手写而非 TypeScript 实现产生、ambient branch 破坏逐字节复现。任务继续保持 `review`。
- 2026-08-06：提交 `126a30d` 将固定 commit 的真实 `buildRetrievalPlan/getKnowledgeStatus/search` 打包为受版本控制的 Node 22 runtime，并用 TypeScript Compiler API 生成完整契约语义模型；Python 生成器默认只消费跟踪输入，本机源仓库降为可选 hash 审计。
- 2026-08-06：提交 `9bf8ee2` 为 byte-level fixture 固定 LF，关闭 Windows checkout 自动换行导致的 clean-clone hash 漂移。无嵌套仓库的 clean clone 定向 11/11、全量 142/142；branch 与 detached checkout 的三份输出逐字节一致。
- 2026-08-06：第二轮独立 Review 确认上一轮两个 P1、一个 P2 均已关闭，新增一个 P2 和一个 P3 文档一致性 finding：验收条件仍误写需要分支字段，MASTER PLAN 的 pnpm 版本过期。已改为只记录不可变 commit/tree 并明确排除 ambient branch，同时统一当前 pnpm 为 11.16.0；任务继续保持 `review`。
- 2026-08-06：独立复审 `948bb97..7dc8f07` 通过，无新增 P0-P3 findings；定向测试 11/11、Markdown 24 个文件、治理引用 7/7、敏感信息 0 命中，TASK-002 与运行时代码 0 变更，嵌套仓库状态和文件指纹未变化。TASK-001 满足 DoD，状态更新为 `done`。

## 验证结果

### Python 与仓库门禁

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 冻结依赖同步完成 |
| `uv run ruff check .` | 0 | 通过 |
| `uv run pytest` | 0 | 142/142 通过 |
| `uv run mypy apps src tests scripts` | 0 | 41 个源文件无问题 |
| `uv run pytest tests/baseline -q` | 0 | 3/3；核对 Python/包发现、CI 结构、依赖与 migrations 边界 |
| `uv run pytest tests/knowledge_reference -q` | 0 | 8/8；完整 Compiler API Schema、真实 TypeScript API 输出、clean-checkout、detached、确定性、敏感信息和生产 import 隔离 |
| clean clone（无 `knowledge_research/`）全量 pytest | 0 | 142/142；复现并关闭 CI P1 |
| clean clone 基线生成两次并比较 SHA-256 | 0 | `353D4C…FD4`、`6946A8…5EF`、`370F5D…FA2`，三个文件均 byte-identical |
| 同 commit 的 branch 与 detached checkout 生成对比 | 0 | 三个文件均 byte-identical；manifest 不再包含 ambient branch |
| `git diff --check` | 0 | 通过 |
| Markdown 围栏与治理引用检查 | 0 | 通过 |
| 跟踪文件真实 Key、私钥、个人绝对路径扫描 | 0 | 0 命中 |

### knowledge_research 可重复项

所有安装、build 和测试均在 `tmp/` 中从 `git archive HEAD` 解出的 clean tree 执行，未在嵌套仓库工作树中生成文件。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `corepack pnpm@8.15.9 install --frozen-lockfile --ignore-scripts` | 0 | 279 包仅用于隔离审计；不是完整安装通过 |
| `$env:CI='true'; corepack pnpm@8.15.9 -r run build` | 0 | core/cli/skill/mcp 四个 workspace package 构建通过 |
| core parser/logger 定向 Vitest | 0 | 2 files，15/15 |
| skill 定向 Vitest | 0 | 1 file，20/20 |

### knowledge_research 不可重复或未完成项

| 命令/检查 | 退出码 | 实际结果 |
|---|---:|---|
| `pnpm install --frozen-lockfile`（pnpm 11.16.0） | 1 | `ERR_PNPM_LOCKFILE_BREAKING_CHANGE`；clean HEAD 锁文件格式为 6.0 |
| `corepack pnpm@8.15.9 install --frozen-lockfile` | 1 | `better-sqlite3` 在 Node 22 下无可用预构建，node-gyp 找不到 Visual Studio C++ workload |
| `corepack pnpm@8.15.9 build` | 1 | 上游 root script 内部调用裸 `pnpm`，重新落到 pnpm 11 并触发锁文件兼容错误；改用显式递归命令的审计 build 通过 |
| `$env:CI='true'; corepack pnpm@8.15.9 -r run test` | 1 | core：11 files 中 2 通过、9 失败；108 tests 中 36 通过、72 失败。失败包含缺失 fixture、不可用 `better-sqlite3` 原生绑定及 clean HEAD 既有断言失败；递归执行遇首个 package 失败后停止 |
| `corepack pnpm@8.15.9 run eval:regression` | 1 | 审计环境因 `sharp` 原生绑定缺失先退出；clean tree 还缺少该命令要求的 fixture 和 Python 脚本 |
| clean tree 输入检查 | — | 不存在 `fixtures/files`、`fixtures/regression/mvp-query-suite.json`、`scripts/eval_regression.py`；未补造，因此完整 contract/regression/eval 不可重复 |

### 嵌套仓库保护证据

- 前后 HEAD 均为 `59b8b513bb40909e214b2f47758d99336dcaca7b`，前后 porcelain v2 均且仅有相同两条 `.M`；
- `docs/CLI命令说明.md`：前后长度 `11929`，SHA-256 `AD99352945A4B2D88EC2DCFB51D977AEA023D9E1024EC9CF8064CA527048192F`；
- `docs/feishu-wiki-数据构建检索测试报告.md`：前后长度 `25235`，SHA-256 `13C4E4476D9929513D7F9EB27269B8492F448BD19B6AC7E278282DDAEC113B27`；
- 嵌套工作树未出现 `node_modules` 或 `dist`，两处用户修改没有被读取进 fixture、修改、清理、暂存或提交。

## Codex Review

结论：通过，无新增 P0-P3 findings。独立复审范围为 `948bb97..7dc8f07`；完整任务实现范围为 `1157c20..7dc8f07`。TASK-001 已完成，可按 MASTER PLAN 开始下一项 TASK-002，但本次状态收尾不实施 TASK-002。

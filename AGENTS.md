# Codex 项目指引

本仓库由 Codex 负责端到端开发、测试、文档和验证。开始任何任务前，先读取本文件、`docs/plans/CODEX_TRANSITION_ADDENDUM.md`、`docs/plans/MASTER_PLAN.md`、`docs/plans/DECISION_LOG.md` 和对应的 `docs/tasks/TASK-*.md`。

## 事实源优先级

1. 已批准的业务规则、权限要求和专家结论；
2. `AI赋能影像体验评测项目_概要设计_v1.7.md`；
3. `飞书影像体验打分知识底座资料清单与建设建议.md`；
4. `AI赋能影像体验评测项目_详细设计_正式稿_v1.4.md`，其中后出现的增量修订优先；
5. `docs/plans/CODEX_TRANSITION_ADDENDUM.md`，只在开发工具、职责、任务循环和 M0 启动顺序上覆盖正式稿中的 Cursor 历史表述；
6. `docs/plans/DECISION_LOG.md`、ADR、任务契约和代码。

发生上位事实冲突时停止受影响实现，记录证据和门禁，不自行修改 KEP/KEI、KKEP/NSM、权重、阈值、准出线或 MP Block。

## 不可突破的实现边界

- 后端统一使用 Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic；前端使用 React + TypeScript。
- PostgreSQL 是唯一业务事实库；Redis 只做唤醒、缓存和协调；大文件通过 Storage 接口保存。
- 解析、字段映射、单位换算、质量校验和评分必须是确定性实现。模型只做意图解析、解释和候选结论，不得生成正式分数、审批知识或发布报告。
- 首阶段只维护一个 Dify Dataset。`basic_qa`/`dify_test` 保留为回归和回滚路径；受控编排 profile 只能在明确任务和 ADR 批准后启用。默认 profile 不得加载凭据或访问真实服务；真实 Dify/TranAI 契约未确认时使用同契约 FakeProvider，禁止猜测接口。任何 profile 都不得放宽确定性评分、正式报告发布和权限边界。
- `knowledge_research/` 是只读 TypeScript 行为参考。先冻结契约、fixture 和回归结果，再迁移到 Python；不得把它加入生产运行时。
- `candidate_disabled` Provider 默认不得加载凭据、发起网络请求或引入生产依赖。
- 不把真实密钥、S2/S3 原文、个人绝对路径、模型思维过程或未脱敏数据提交到仓库、日志、报告和 fixture。

## Codex 工作循环

1. 检查当前工作区和任务依赖，只处理一个任务契约的范围。
2. 在任务文件中冻结目标、非范围、影响面、验收条件、必测用例和回滚方式。
3. 实现最小纵向切片，同步代码、Schema、migration、测试和文档。
4. 运行任务指定的 lint、typecheck、test、build 和必要的真实启动验证；记录命令和结果。
5. 基于完整 diff 做实现自查，再由独立 Codex review 任务或新对话做净上下文审查。
6. 修复 P0/P1；P2 必须修复或登记明确后续任务。全部 DoD 通过后才更新 `MASTER_PLAN.md`。

根 Git 仓库已经建立。每个编码任务使用独立分支或 Codex worktree 隔离；只有依赖和修改范围互不重叠的任务才可并行，禁止多个任务同时修改同一文件。

## 验证约定

- 使用 `rg`/`rg --files` 搜索；修改文件使用补丁方式。
- Python 工程建立后默认使用 `uv sync --frozen`、`uv run ruff check .`、`uv run pytest` 和任务指定的类型检查。
- 前端工程建立后默认使用 `pnpm --dir apps/web` 下的 lint、test、build 和 Playwright 命令。
- 外部 Dify、TranAI、飞书、Document Mind 或 OpenSearch 测试必须使用显式受控 profile；默认测试不得依赖真实服务。
- 聊天中的“已完成”不构成验收证据；结果必须写入任务文件。

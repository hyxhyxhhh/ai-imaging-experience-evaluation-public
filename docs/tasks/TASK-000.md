# TASK-000 Codex 开发治理与仓库准备

状态：done
实施者：Codex  
审查：独立 Codex review 任务  
关联里程碑：M0

## 背景与目标

原正式稿以“Codex 计划/Review + Cursor 编码”为前提，但公司未提供 Cursor 账号，已提供 Codex 额度。本任务建立 Codex-only 开发治理和可审计任务基线，为后续代码实施准备 Git、工具链和目录约束。

## 范围

- 建立根 `AGENTS.md`；
- 建立 Codex 开发方式调整附录、MASTER PLAN、DECISION LOG 和任务模板；
- 盘点 Git、Python、uv、Node、pnpm 和现有代码状态；
- 建立适合真实数据与 Python/Node 工程的 `.gitignore`；
- 明确根 Git 初始化和初始基线提交方案。

## 非范围

- 不创建业务代码；
- 不安装依赖或调用真实 Dify/TranAI；
- 不修改正式评分规则、状态机、数据模型或业务验收指标；
- 不改写 `knowledge_research/`；
- 旧文档中的 Cursor 决策作为历史保留，由调整附录覆盖，不在本任务内批量改写历史正文。

## 输入与依赖

- `AI赋能影像体验评测项目_详细设计_正式稿_v1.4.md`；
- 用户确认：公司未提供 Cursor 账号，已提供 Codex 额度；
- Codex 当前官方项目指导和 worktree 能力说明。

## 契约/数据/状态影响

只影响开发治理与计划，不影响运行时 API、Schema、数据库和业务状态。

## 验收条件

- [x] 正式稿全文已核读并形成项目理解；
- [x] `CODEX_TRANSITION_ADDENDUM.md` 明确覆盖范围和当前职责；
- [x] `AGENTS.md` 明确事实源、技术边界、安全红线和验证流程；
- [x] `MASTER_PLAN.md` 记录当前状态、M0 顺序、关键路径和外部门禁；
- [x] `DECISION_LOG.md` 记录 Codex-only、独立 review、Git 和 FakeProvider 决策；
- [x] `.gitignore` 覆盖真实数据、临时目录、密钥和 Python/Node 构建产物；
- [x] 工具链盘点完成并保留 2026-08-04 uv 缺失历史快照；当前状态以 MASTER PLAN 为准；
- [x] 根 Git 仓库初始化并形成可审查基线；
- [x] 独立 Codex review 无未解决 P0/P1。

## 必测用例

- Markdown 标题和代码围栏结构检查；
- 检查当前开发入口不再把 Cursor 账号作为前置门禁；
- 检查计划引用的文件均存在；
- Git 初始化后检查真实数据、临时目录、密钥和构建产物不会被跟踪。

## 风险与回滚

- 历史说明不能批量覆盖。处理：保留原记录，以带日期的调整附录明确现行决定。
- 没有 Git 时无法可靠 diff/review。处理：本任务完成前只串行修改，并把 Git 初始化列为未完成验收项。
- 回滚：删除新增治理资产；业务与技术设计正文未被改写。

## 实施记录

- 2026-08-04：完整核读详细设计正文 v1.5 的 24 章。
- 2026-08-04：确认根目录不是 Git 仓库；`docs/plans`、`docs/tasks`、`docs/adr` 原本不存在。
- 2026-08-04：确认 Python 3.12.6、Node 22.23.1、pnpm 11.9.0、Git 2.55.0 可用，`uv` 未安装。
- 2026-08-04：创建 Codex 项目指引、开发调整附录、主计划、决策日志、任务模板、`.gitignore` 和首批任务。
- 2026-08-04：初始化根 Git `main`，提交本地资料基线 `26e15d9`；根仓库未配置 remote。现有 `knowledge_research/` 保留独立 Git 历史及用户未提交改动，根仓库暂时忽略，待 TASK-001 冻结迁移。
- 2026-08-06：独立 Review 登记 P1：`AGENTS.md` 的“只启用 basic_qa”绝对限制与 DEC-008/ADR-0003 已批准的受控编排 profile 冲突；登记 P2：`AGENTS.md` 和 Codex 调整附录仍把根 Git/uv 的 2026-08-04 状态表述为当前状态。
- 2026-08-06：在 `codex/task-000-remediation` 分支修复 findings。`AGENTS.md` 保留唯一 Dataset、basic_qa/dify_test 回归回滚、默认零凭据/零真实网络及确定性评分/报告/权限边界，并只允许经任务和 ADR 批准的受控编排 profile；Git 规则更新为已建根仓库后的分支/worktree 隔离。
- 2026-08-06：`CODEX_TRANSITION_ADDENDUM.md` 不删除或改写原始事实，将根 Git、uv 和启动门禁显式标记为“2026-08-04 生效时快照”，当前状态统一指向 MASTER PLAN；MASTER PLAN 中 TASK-000 仍为 `review`，仅登记 findings 已修复、等待复审，TASK-001 状态未推进。

## 验证结果

- `git status --short --branch`：基线提交后根仓库干净。
- `git check-ignore -v --no-index`：`data/`、`tmp/`、`tmp_score_review/`、`.env`、`node_modules/`、`tests/artifacts/` 和 `knowledge_research/` 均命中预期规则。
- findings 修复提交前尚未完成独立 Codex review，因此当时任务保持 `review`；最终独立复审结论见下文。

### 2026-08-06 Review findings 修复验证

| 命令/探针 | 退出码 | 实际结果 |
|---|---:|---|
| `git -c core.quotePath=false ls-files '*.md'` + PowerShell 围栏奇偶检查 | 0 | 22 个跟踪 Markdown 全部检查，未闭合代码围栏 0 |
| 15 项治理事实源 `Test-Path -PathType Leaf` 清单 | 0 | `AGENTS`、计划、任务模板、ADR、正式设计和环境示例等引用缺失 0 |
| 10 项 `git check-ignore -v --no-index` 探针 | 0 | `data`、`tmp`、`tmp_score_review`、`.env`、`node_modules`、`dist`、`tests/artifacts`、`knowledge_research`、`.venv`、`__pycache__` 全部命中明确规则 |
| `git ls-files --error-unmatch .env.example`；`git ls-files .env` | 0 | `.env.example` 仍被跟踪；`.env` 跟踪数 0 |
| `git grep -I -E` 真实 Provider Key/私钥/个人绝对路径模式 | 0 | 跟踪文件中真实 Key 或私钥命中 0，个人绝对路径命中 0 |
| 根分支、变更白名单、`git diff --exit-code -- docs/tasks/TASK-001.md`、`git diff --check` | 0 | 分支为 `codex/task-000-remediation`；仅本任务 4 份治理文件变化；TASK-001 diff 0；diff 检查通过 |
| `knowledge_research` porcelain v2 + 文件 SHA-256/长度 + working/index blob 对比 | 0 | 仍为原有 2 条 `.M`；两文件 SHA-256、长度、working blob、index blob 与修复前完全一致 |
| AGENTS/附录/MASTER PLAN/TASK-000 语义断言 | 0 | 唯一 Dataset、受控 profile、默认零凭据/零真实网络、Git 当前状态、历史快照、TASK-000 review 与 TASK-001 原状态全部满足 |

首次围栏脚本因 Git 默认转义中文路径退出 1，改用 `core.quotePath=false` 后完成全量检查；首次引用清单误写不存在的 `TASK-TEMPLATE.md` 退出 1，仓库核对确认实际模板为 `docs/tasks/TEMPLATE.md`，活跃治理文件未引用错误路径，按真实文件名重跑通过。两次均为只读检查脚本修正，不是产品或治理文件验证失败。

本修复仅修改治理 Markdown，按任务范围未运行运行时代码测试，也未访问 Dify 或读取 `.env` 内容。

## 独立 Review findings 与修复

| 优先级 | Finding | 修复位置 | 处理结果 |
|---|---|---|---|
| P1 | 首阶段“只启用 `basic_qa`”与 DEC-008/ADR-0003 的受控编排决策冲突 | `AGENTS.md`“不可突破的实现边界” | 改为唯一 Dataset + basic_qa/dify_test 回归回滚 + 经任务/ADR 批准的受控编排；默认 profile 继续零凭据、零真实网络，确定性评分、正式报告和权限红线不变 |
| P2 | 根 Git/uv 的 2026-08-04 原始状态在活跃治理文件中被误读为当前状态 | `AGENTS.md`“Codex 工作循环”；`CODEX_TRANSITION_ADDENDUM.md` 顶部、5、7、8 节 | AGENTS 更新当前 Git 隔离规则；附录原始事实完整保留并标注为生效时快照，当前状态指向 MASTER PLAN |

修复提交 `b197fa7` 完成后任务继续保持 `review` 等待独立复审；本次独立复审通过后才按流程更新为 `done`。TASK-001 仅标记为下一项可执行任务，本收尾不启动其实施。

## 独立复审结论

- 复审范围：`7cd6262..b197fa7`。
- 复审结论：通过，无新增 P0、P1、P2、P3 findings。
- 复验摘要：确认唯一 Dify Dataset、`basic_qa`/`dify_test` 回归回滚、经任务和 ADR 批准的受控编排、默认零凭据/零真实网络、确定性评分/正式报告/权限边界保持一致；根 Git 与 uv 的历史状态已明确标记为 2026-08-04 生效时快照，当前状态指向 MASTER PLAN。
- 范围复核：修复只涉及 `AGENTS.md`、Codex 调整附录、MASTER PLAN 和 TASK-000；未推进 TASK-001 实施，未修改运行时代码、Dify 或 `knowledge_research/`。
- DoD：独立复审通过且 P0-P3 清零，TASK-000 状态更新为 `done`。

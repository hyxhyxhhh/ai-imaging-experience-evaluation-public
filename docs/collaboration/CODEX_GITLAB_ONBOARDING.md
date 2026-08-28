# 企业 GitLab 与 Codex 协作手册

## 1. 项目与权限

- GitLab 群组：`AI影像体验评测`（Private）
- 项目：`ai-imaging-experience/ai-imaging-experience-evaluation`（Private）
- 企业实例版本：GitLab CE 11.4.6；部分新版审批/分支规则能力不可用时，以 protected branch、Maintainer 合并和独立 Review 记录补足。
- 负责人：Maintainer，负责权限、任务冻结、权威边界和最终合并。
- 协作者：Developer，可拉取代码、创建 `codex/*` 分支和 Merge Request，不得直接写入受保护的 `main`。
- 一个 TASK 对应一个短分支和一个 Merge Request。实施与 Review 使用不同 Codex 对话。

成员加入由 Maintainer 在 GitLab 群组 `Members` 页面完成：搜索同事企业 GitLab 用户名，角色选择 `Developer`，不设置无必要的到期日。优先加到群组而不是单个项目，后续同组项目可继承权限。

## 2. 同事电脑准备

推荐使用 Windows 11，并安装：

- Git 2.55 或兼容版本；
- Codex Desktop，登录同事自己的企业许可账号；
- Python 3.12.x；
- uv 0.11.32；
- Node.js 22.x 与 pnpm 11.16.0；
- PostgreSQL 16.x（需要运行真实数据库测试或 formal MVP 时）。

每名开发者使用自己的 clone、PostgreSQL 实例和本机环境文件。禁止共享工作目录、数据库密码、Dify/飞书密钥或 `.env`。凭据只通过公司批准的密钥渠道分发。

根目录 `/knowledge_research/` 是被忽略的嵌套只读参考仓库，不进入企业 GitLab。`docs/third_party/knowledge_research/BASELINE.md` 及 `tests/fixtures/knowledge_reference/` 是 TASK-001 从固定 commit 生成并经过安全检查的契约/行为基线，允许进入 Git；它们不是嵌套仓库、真实知识语料或生产运行时依赖。

## 3. 首次克隆与离线基线

当前企业实例只提供 HTTP Clone URL，且本机到 GitLab 的 SSH 22 端口实测超时。该条件下 Git Credential Manager 会默认拒绝不安全 remote。公司网络策略修复 HTTPS 或 SSH 前，只能在受控企业内网显式允许该 remote；用户名和密码/Token 必须在系统凭据弹窗输入，禁止写进命令、URL、脚本或 `.env`：

```powershell
git -c credential.allowUnsafeRemotes=true clone http://gitlab.example.com/ai-imaging-experience/ai-imaging-experience-evaluation.git
Set-Location ai-imaging-experience-evaluation
git config credential.allowUnsafeRemotes true
git switch main

uv sync --frozen
pnpm --dir apps/web install --frozen-lockfile
uv run ruff check .
uv run pytest
uv run mypy apps src tests scripts
pnpm --dir apps/web contracts:check
pnpm --dir apps/web lint
pnpm --dir apps/web test
pnpm --dir apps/web build
```

HTTP 会降低传输层凭据保护，属于企业 GitLab 11.4.6 的现存基础设施门禁，不应推广到公网或非受控网络。项目后续应由 GitLab 管理员启用 HTTPS 或恢复 SSH 访问；切换后立即删除本地 `credential.allowUnsafeRemotes` 例外。

上述默认测试不读取真实外部凭据；显式 PostgreSQL、Dify 和飞书 profile 需要各自的本机配置。数据库安装、migration 和 formal MVP 启动以根目录 `README.md` 为准，不复制负责人电脑上的密码或数据目录。

## 4. Codex 初始化

在 Codex Desktop 中选择 `Open folder`，打开 clone 根目录。新建“开发实施”对话，第一条提示词使用：

```text
你是本项目开发实施角色。开始前完整读取 AGENTS.md、
docs/plans/CODEX_TRANSITION_ADDENDUM.md、docs/plans/MASTER_PLAN.md、
docs/plans/DECISION_LOG.md 和本次 TASK 文件。一次只实施一个已冻结任务；
从最新 origin/main 创建 codex/<task-id>-<slug> 分支。同步代码、契约、migration、
测试和文档，运行任务规定的全部门禁；不得读取或提交他人的 .env、真实密钥、
受控原文、运行产物或 knowledge_research 修改。完成后推送分支、创建 Draft MR，
把精确 diff 范围、验证结果和未完成项交给独立 Review 对话，不自行合并。
```

Codex 必须在同事自己的 clone 中工作，不得连接负责人当前工作目录。首次任务建议先做只读环境检查；发现工具版本或 PostgreSQL profile 不满足时，记录准确门禁，不修改业务规则绕过测试。

## 5. 日常分支与 MR 流程

```powershell
git switch main
git pull --ff-only origin main
git switch -c codex/task-011a-feishu-mvp

# Codex 实施、测试并提交后
git push -u origin codex/task-011a-feishu-mvp
```

随后从该分支向 `main` 创建 Draft Merge Request，使用仓库模板填写 TASK、边界、命令和退出码。独立 Review 对话只审查明确的 `<base>..<head>`；修复完成且 Pipeline、审批和 P0/P1 门禁满足后，由 Maintainer 合并并删除远端任务分支。

## 6. 冲突与安全处理

- 不使用 `git reset --hard`、强制推送或在 `main` 直接开发。
- 拉取时优先 `git pull --ff-only`；需要 rebase 时先确认任务分支无他人共同修改。
- 两个任务会修改同一文件时禁止并行，先在 MASTER PLAN 中排序。
- 意外提交密钥时不能只删除文件：立即停止推送、轮换密钥，并由 Maintainer决定历史清理。
- 当前企业实例未提供 Shared Runner 或 Group Runner。注册受控 Runner 前，Pipeline 会等待；本地全量门禁仍必须执行并记录，不能标记为通过。

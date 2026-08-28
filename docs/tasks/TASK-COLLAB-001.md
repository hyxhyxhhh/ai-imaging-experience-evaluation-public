# TASK-COLLAB-001 企业 GitLab 协作基线

状态：done

- 日期：2026-08-10
- 实施分支：`codex/task-collab-001`
- 起点：`5dc1b69`
- 目标平台：企业内部 GitLab `http://gitlab.example.com/`
- 后续业务任务：`TASK-011A` 企业飞书 MVP 通道

## 目标

把当前仅存在于负责人电脑的根 Git 仓库整理为两名开发者可安全协作、可通过 Codex 独立实施与 Review、可在干净电脑重复部署的企业 GitLab 项目。首次发布必须保留现有完整历史，同时防止本机配置、真实凭据、运行数据、受控工作簿、嵌套参考仓库和 Codex 临时文件进入远端。

## 范围

1. 将当前完整成果快进为权威 `main`，只首次推送 `main` 与当前协作任务分支，不推送全部历史本地任务分支。
2. 在企业 GitLab 创建 Private 项目，配置根 remote、保护 `main` 和 Merge Request 工作流。
3. 增加 GitLab CI、MR 模板、CODEOWNERS/Review 说明、同事 Codex 初始化与本地部署手册。
4. 扩充忽略和安全扫描，明确 `.codex-imported/`、`.env*`、`data/`、运行产物及 `knowledge_research/` 边界。
5. 在无受控数据、无 `.env`、无嵌套仓库的干净 clone 中验证默认离线门禁；真实 PostgreSQL 与外部 Provider 使用独立受控配置。
6. 将当前 Review/开发对话沉淀为仓库上下文，创建下一阶段两条新角色对话，并把旧对话标记为历史版本。

## 非范围

- 不实施 TASK-011A 飞书业务代码。
- 不上传真实工作簿、Dify/飞书密钥、数据库密码或本机运行数据。
- 不把 `knowledge_research/` 转成 submodule，不修改其 HEAD、remote 或两处用户既有修改。
- 不开放 GitLab 项目为 Public/Internal，不授予同事 Maintainer/Owner。
- 不因 CI Runner 暂不可用而放宽本地质量门禁或把密钥写入 CI 文件。

## 协作规则

- 负责人为 Maintainer；同事为 Developer。
- `main` 禁止直接 push 和 force push，只允许通过 Merge Request 合并。
- 每个任务使用 `codex/<task-id>-<slug>` 短分支；一个任务一个 MR。
- 实施者与 Review 对话分离；P0/P1 清零，P2 修复或登记后才合并。
- 两名开发者各自使用独立 clone、本地 PostgreSQL 与本地忽略配置，不共享工作目录或 `.env`。

## 验收条件

- [x] GitLab Private 项目创建成功，`origin` 指向企业 GitLab。
- [x] 远端 `main` 指向当前批准基线，保护规则禁止任何人直接 push，只有 Maintainer 可合并。
- [x] 同事可被添加为 Developer，并有可执行的加入步骤；实际添加等待同事企业 GitLab 用户名。
- [x] `.gitlab-ci.yml` 可解析；企业实例当前无 Shared/Group Runner，已明确记录外部门禁且本地全量通过。
- [x] MR 模板、CODEOWNERS/Review 说明和 Codex 本地部署手册进入仓库。
- [x] 干净 clone 中 `uv sync --frozen`、Ruff、默认 pytest、mypy、前端 frozen install/contracts/lint/test/build 通过。
- [x] 跟踪文件和完整待推送历史不含有效凭据、私钥、个人绝对路径、真实数据库 URL或真实临时隧道 URL。
- [x] 根仓库不跟踪真实 Office/PDF/CSV 数据文件、`.env`、运行产物、`.codex-imported/` 或根目录嵌套 `knowledge_research/`；TASK-001 的受控契约/行为基线除外。
- [x] 两条新角色对话获得版本化上下文；旧 Review/开发对话已改名为历史版本。

## 回滚

1. 首次推送前保留本地完整仓库和分支；GitLab 创建失败不改变本地事实源。
2. remote 配置错误时只移除或修正 `origin`，不重写提交历史。
3. CI 失败时保留本地门禁，修复 CI/Runner 配置后再启用 required pipeline，不删除测试。
4. 成员权限错误时立即降级或移除成员，轮换任何已暴露凭据；Git 无法撤回已授权用户已完成的 clone。

## 验证记录

### GitLab 事实

- 创建 Private 群组 `ai-imaging-experience` 与 Private 项目 `ai-imaging-experience-evaluation`。
- 企业实例为 GitLab CE 11.4.6；项目默认分支为 `main`。
- 远端 `main` 首次推送为 `5dc1b693bcb9925fffbeff4358efacbb2467888d`；协作分支 `codex/task-collab-001` 已推送。
- `main` 保护规则实测为 Allowed to merge `Maintainers`、Allowed to push `No one`；force push 和删除由 protected branch 拒绝。
- Auto DevOps 已关闭，避免没有仓库 CI 文件的分支生成误导性默认流水线。
- Shared Runner、Group Runner 均为 0；协作分支 Pipeline 能创建但处于 `pending/stuck`，不得记为 CI 通过。
- SSH 22 端口在本机企业网络实测超时；Clone URL 只有 HTTP。首次 push 由 Git Credential Manager 在显式 `credential.allowUnsafeRemotes` 下完成，OAuth 缺失警告不影响 push，但 HTTPS/SSH 仍是待管理员修复的基础设施门禁。

### 本地与干净 clone 门禁

- `uv sync --frozen`：退出码 0。
- `uv run ruff check .`：退出码 0。
- 默认 `uv run pytest`：`512 passed, 74 skipped`。
- 显式真实 PostgreSQL `uv run --env-file .env.task003.local pytest`：`586/586`。
- `uv run mypy apps src tests scripts`：123 个源文件通过。
- 前端 frozen install、contracts、lint、Vitest `57/57`、build：全部退出码 0。
- `.gitlab-ci.yml` 使用 PyYAML 解析：退出码 0。
- 无 `.env`、受控工作簿和嵌套参考仓库的本地 clean clone：Ruff 无缓存模式、默认 pytest `510 passed, 76 skipped`、mypy、前端全部门禁通过。额外 2 个 skip 是预期的批准评分源未随 Git 分发。
- clean clone 首次 Ruff 因 Windows 嵌套临时目录拒绝创建缓存退出 2；改用官方 `--no-cache` 后通过，未修改规则或跳过文件。

### 安全与协作

- 待推送历史中真实 Key、私钥、个人绝对路径匹配为 0。
- 一个认证数据库 URL 形状只存在于 `tests/database/test_schema_and_security.py` 的 synthetic 否定测试；`trycloudflare.com` 只存在于三处 synthetic tunnel 对抗测试，不是真实隧道。
- 根仓库跟踪的 `.env`、Office/PDF/CSV、`.codex-imported/`、根目录嵌套 `knowledge_research/` 和运行产物为 0；`.env.example`、第三方基线说明与 synthetic 行为 fixture 不是受控数据。
- Review P2 已澄清：`docs/third_party/knowledge_research/BASELINE.md` 和 synthetic fixtures 是从固定 TypeScript commit 冻结的受控行为基线，不是被忽略的根目录嵌套仓库或真实语料；协作手册已明确该例外。
- 追加忽略 `.envrc`、`.direnv/`、`*.secret`、`dumps/`、`*.dump` 与 `*.sql.gz`，覆盖常见本机凭据和数据库导出变体，同时不屏蔽未来受版本控制的普通 `.sql` migration。
- 版本化上下文：`docs/handoffs/REVIEW_CONTEXT_V1.md`、`DEVELOPMENT_CONTEXT_V1.md`。
- 新 Review 对话：`AI影像评测｜Review与规划｜飞书优先`；新开发对话：`AI影像评测｜开发实施｜TASK-011A飞书`。
- 旧对话已改名为 `历史｜AI影像评测 Review与规划｜M0+GitLab前` 与 `历史｜AI影像评测 开发实施｜M0+GitLab前`。

### Git 与 Review

- 起点：`5dc1b693bcb9925fffbeff4358efacbb2467888d`。
- 实施提交：`50df736`、`c350d47`、`7efb8fe` 及本验证记录提交。
- 独立 Review 使用 `5dc1b693..630f629`；首次发现的 1 个 P2 已由 `630f629` 修复，复审确认 P0/P1/P2/P3 均为 0。
- GitLab Merge Request [!1](http://gitlab.example.com/ai-imaging-experience/ai-imaging-experience-evaluation/merge_requests/1) 已合并到受保护 `main`，合并提交为 `5a40867833f682cb70914775d82e21dc6fc1722d`。
- 企业实例当前无 Shared/Group Runner；流水线可创建但会 pending/stuck。该基础设施缺口继续登记，不影响已由本地与干净 clone 门禁、独立 Review 和受保护 MR 完成的协作基线验收。

# Codex 开发方式调整附录

版本：v1.0  
生效日期：2026-08-04  
状态：实施中

历史状态说明：本附录中关于根 Git、uv 和首次启动门禁的“当前”描述，是 **2026-08-04 生效时快照**，保留用于追溯，不随实施进展覆盖。当前仓库、工具链和任务状态统一以 `docs/plans/MASTER_PLAN.md` 的“当前基线”和任务表为准。

## 1. 修订原因与适用范围

公司未提供 Cursor 企业账号或报销账号，已提供 Codex 使用额度。自本附录生效起，项目采用 Codex 端到端开发方式。

本附录只调整开发工具、职责、任务循环、质量审查方式和 M0 启动顺序；不改变详细设计中的业务范围、技术栈、状态机、数据模型、确定性评分边界、权限、安全、验收指标和 M0-M4 产品目标。

凡以下现行文件把 Cursor 账号、Cursor 编码或 Codex/Cursor 双 Agent 分工作为实施前提，均以本附录为准：

- `AI赋能影像体验评测项目_详细设计_正式稿_v1.4.md` 第 19、22.4、23.4、23.5 节及正文中的同类表述；
- `AI赋能影像体验评测项目_API服务申请清单_v1.4.md` 的开发工具申请项；
- `AI赋能影像体验评测项目_FastAPI迁移上下文.md` 中 2026-08-03 的 Cursor 历史决定。

上述文件中的历史记录继续保留用于追溯，不再作为当前开发门禁。业务运行时的 Dify、TranAI、公司知识服务、飞书和其他 Provider 账号仍按原门禁执行，不能用 Codex 额度替代。

## 2. 新职责边界

| 角色 | 负责 | 不负责 |
|---|---|---|
| Codex 实施运行 | 读取基线、拆解任务、编码、调试、测试、文档、迁移、运行验证、更新任务和进度台账 | 修改未批准业务规则；绕过外部账号/安全门禁；以描述代替测试证据 |
| Codex Review 运行 | 在独立任务或新对话中重新读取任务、完整 diff 和验证证据；按 P0-P3 输出 finding | 在 review 阶段静默修改实现；自行批准业务口径 |
| 项目负责人/用户 | 确认优先级、外部权限和范围变化；协调业务输入和验收 | 代替代码级自动化验证 |
| 业务/安全/运维责任人 | 规则、字段语义、密级、角色、Provider、报告和试点审批 | 由 Codex 代替正式审批 |

## 3. 单一事实源

```text
AGENTS.md                              # Codex 每次任务自动读取的项目红线
docs/plans/CODEX_TRANSITION_ADDENDUM.md # 当前开发方式覆盖说明
docs/plans/MASTER_PLAN.md              # 里程碑、任务状态、关键路径和门禁
docs/plans/DECISION_LOG.md             # 当前决策及理由
docs/tasks/TASK-<id>.md                # 单任务契约、实施和验证证据
docs/adr/ADR-<id>.md                   # 技术决策
```

聊天内容不作为唯一事实源。影响范围、接口、状态、数据、权限或验收的结论必须进入任务、ADR 或正式设计修订。

## 4. Codex 工作循环

1. 读取 `AGENTS.md`、MASTER PLAN、DECISION LOG、当前任务和相关代码；
2. 冻结任务目标、范围、非范围、依赖、影响面、验收条件、必测用例和回滚；
3. Codex 实现最小纵向切片，同步代码、Schema、migration、测试和文档；
4. 运行 lint、类型检查、单元/契约/集成测试、build 和任务要求的启动验证；
5. 实施运行基于完整 diff 做自查并记录结果；
6. 独立 Codex Review 运行只输出 finding；
7. 回到实施任务修复 finding，重新运行受影响测试；
8. P0/P1 清零、P2 有明确结论且 DoD 全部通过后标记 done；
9. 更新 MASTER PLAN、风险、门禁和下一任务。

Codex 可以完成代码 review，但不能把同一上下文中的自我评价当成独立审查。涉及规则、权限、正式评分、报告发布或验收的结论，仍须相应责任人审批。

## 5. 仓库与并行策略

- **2026-08-04 生效时快照：** 当时根目录不是 Git 仓库。在根 Git、`.gitignore` 和初始基线完成前，只允许串行修改。
- 建立 Git 后，一个编码任务对应一个分支或 Codex worktree；同一文件不得由多个任务并发修改。
- 可并行任务必须依赖已冻结 contracts，且分别修改互不重叠的模块。
- worktree 中只携带任务需要的受控配置；真实密钥、S2/S3 文件和个人目录不复制到并行环境。
- 每个任务建议 0.5 至 1.5 个有效开发日；同时修改状态机、数据库、API 和前端的任务必须拆分。

## 6. 调整后的 M0 顺序

1. `TASK-000`：Codex 治理、根 Git、AGENTS、计划/任务台账和工具链检查；
2. `TASK-001`：Python/FastAPI/uv 根工程、测试基线、CI skeleton 和 TypeScript 行为冻结；
3. `TASK-002`：Pydantic contracts v1，包含 ParsedQuery、AgentRouter、Dify 和引用契约；
4. `TASK-003`：PostgreSQL/Alembic/repository skeleton；
5. `TASK-004`：FastAPI API skeleton、FakeModel、FakeDify、统一错误和 OpenAPI；
6. `TASK-005`：Web shell、`/chat` 和基于 FakeProvider 的可重复 E2E；
7. `TASK-005A/B/C`：在真实账号到位后登记唯一 Dataset、完成 `basic_qa` 金标和真实 Dify/TranAI Gateway POC；
8. `TASK-006`：M0 回归和阶段结论。

真实 Dify/TranAI 未就绪不阻塞第 1 至 6 项，但 M0 只能标记为“本地契约/模拟链路完成”，不能标记为“真实平台验收完成”。

## 7. 首次启动门禁（2026-08-04 生效时快照）

| 门禁 | 2026-08-04 状态 | 当时处理 |
|---|---|---|
| Codex 额度 | 已具备 | 不再申请 Cursor 账号 |
| 根 Git 仓库 | 未建立 | TASK-000 完成 |
| uv | 本机未安装 | TASK-001 安装并锁定 |
| Dify Workspace/Dataset/API | 待提供 | contracts + FakeProvider 先行 |
| TranAI 模型/配额/网络 | 待提供 | FakeModel 先行，不猜测模型 ID |
| 20-30 条基础问答金标 | 待整理 | TASK-005B，由业务确认 |
| 可执行评分公式样例 | 待专家确认 | 不阻塞 M0，阻塞后续确定性评分任务 |

该表只保存附录生效时的原始状态，不表示当前仍未建立 Git 或仍未安装 uv；当前结论不在本历史表重复维护，以 `docs/plans/MASTER_PLAN.md` 为准。

## 8. 2026-08-04 生效结论（历史快照）

Cursor 账号开通从项目关键路径中删除。当时下一项可执行开发任务是 `TASK-000` 的 Git/忽略规则收尾，随后进入 `TASK-001`；其余四个月里程碑和业务门禁保持不变。

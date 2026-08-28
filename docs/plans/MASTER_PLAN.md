# AI 赋能影像体验评测项目 MASTER PLAN

计划版本：v1.0  
基线日期：2026-08-04  
实施方式：Codex 端到端开发  
技术基线：详细设计正文 v1.5 + `CODEX_TRANSITION_ADDENDUM.md` v1.0

## 1. 项目目标

建设一套面向 PreCapture 和 Capture 的影像体验评测系统。系统接收专业实验室结果包，将测量事实、规则版本、来源证据、确定性评分、人工复核、版本/竞品对比、Jira 关联和报告发布串成可追溯、可复算、可审计的业务链。Dify 和大模型负责问答、意图解析、解释和候选分析，不替代实验室测量、确定性计算、业务审批或正式发布。

## 2. 当前基线

| 项目 | 当前状态 | 结论 |
|---|---|---|
| 详细设计 | 文件名 v1.4、正文修订至 v1.5；Codex 开发方式由独立附录覆盖 | 业务与技术设计事实源保持不变 |
| 根代码仓库 | TASK-001 至 TASK-005C、`TASK-COLLAB-001` 与 `TASK-011A` 已完成；企业 GitLab Private 群组/项目及双人 Codex 协作基线已建立 | `TASK-011D` Round 2 代码已完成独立 Review，真实 Provider 受控联调门禁仍 open、禁止启动 Round 3；`TASK-011E` 飞书富展示与公开推理轨迹契约已在最新通过 HEAD 上冻结、尚未派发 Round 1；保留 `TASK-011B` public-S1 bootstrap 与 `TASK-011C` 演示运维编号 |
| 可复用代码 | `knowledge_research/` TypeScript 工程 | 只读行为参考，先冻结再迁移 |
| 本机工具 | Python 3.12.6、uv 0.11.32、Node 22.23.1、pnpm 11.16.0、Git 2.55、PostgreSQL 16.14 可用 | PostgreSQL 仅监听 127.0.0.1，开发/测试库及最小权限角色已验证 |
| Dify/TranAI | Dify Chatflow streaming/API/readiness 契约已确认并已报告发布；Adapter 绑定 Service API `https://dify-service.example.com/v1` 与 `advanced-chat`，采用 SSE 优先、精确历史消息兜底的两级引用契约并剥离 Provider 最终回答推理块；最终真实 smoke 两次退出码 0，真实 Web 验证获得预期 Dataset 引用和 Provider ID；TASK-DEMO-002 独立 Review 已通过；TranAI 仍待确认 | 当前 Dataset 资料为部门已审批正式知识；结构化准备和检索稳定性单独表达。`dify_test`/Fake 仅保留回归与回滚语义，不代表正式 Provider 已接入 formal API |
| 业务门禁 | 正式规则原子、真实结果格式、金标、正式角色、报告模板批准等仍待确认 | 未确认内容保持 candidate/fixture |

## 3. Codex 实施策略

- 一个任务只覆盖可独立验证的最小纵向切片，建议 0.5 至 1.5 个有效开发日。
- Codex 负责计划、实现、测试和文档；实现和审查使用独立任务或新对话，净上下文 review 只输出 finding。
- 外部账号未就绪时先完成 Pydantic 契约、FakeProvider、脱敏 fixture、错误语义和集成测试；真实账号只替换 Adapter。
- M0 只交付 Dify 基础问答 Demo 与契约，不提前实现自动评分、完整工作流或报告发布。
- M0 完成后以受控预演任务推进 Dify 中心化编排：Dify 只做一次结构化语义解析、追问、路由、检索与解释；FastAPI/业务事实库保持唯一的解析、质量校验和确定性评分实现，Web 按 `resultRef` 读取结构化结果。
- 里程碑只按通过验收的任务计入完成率，不按代码量、聊天轮次或 Demo 计数。

## 4. 里程碑

| 里程碑 | 目标 | 退出条件 |
|---|---|---|
| M0 基础问答 Demo 与契约 | 根工程、contracts、FastAPI/Dify Gateway、Web 对话壳、唯一 Dataset、`basic_qa`、20-30 条金标 | Fake 路径全自动通过；凭据到位后真实 Dify 路径通过引用与资料不足验收 |
| M1 知识与数据基座 V1 | 来源台账、权限、规则原子试点、检索/图谱、Dify Evidence 映射、TestRun/上传基线 | 一批真实受控导出可导入、发布、回退、重建；S2/S3 权限通过 |
| M2 实验室结果与评分 POC | 工作簿画像、字段/用例映射、MeasurementResult、质量检查、公式 DSL、候选评分 | 来源定位 100%；阻断数据误评分 0；复算一致率 100% |
| M3 全链路与移交 V1 | 持久工作流、复核、对比、Jira、报告、审计、备份恢复和迁移演练 | 干净环境可重建；接手人独立完成分析、复核、报告和恢复 |
| M4 内网试点与验收 | 正式知识、身份、角色、金标和真实纵向/竞品对比 | 发布门禁、权限、性能和业务验收通过 |

## 5. M0 任务依赖与顺序

| 顺序 | 任务 | 产物 | 状态 | 阻塞 |
|---:|---|---|---|---|
| 0 | `TASK-000` Codex 开发治理与仓库准备 | AGENTS、计划/决策/任务台账、`.gitignore`、根 Git、工具链盘点 | done | 独立复审 `7cd6262..b197fa7` 通过，无新增 P0-P3；根 Git/uv 和治理基线验收完成 |
| 1 | `TASK-001` Python/FastAPI 根工程与知识行为冻结 | Python/uv 基线、目录骨架、CI、本地 profile、TypeScript 契约/fixture/回归快照 | done | 独立复审 `948bb97..7dc8f07` 通过，无新增 P0-P3；保留现有 Demo 与 clean-HEAD 行为基线 |
| D1 | `TASK-DEMO-001` 第一周基础问答 Web Demo 纵向切片 | Pydantic 契约、Fake Gateway、InMemory API、`/chat`、测试与浏览器证据 | review（首轮 findings 已修复） | 仅本地 Fake 能力；P1/P2/P3 修复提交等待独立复审 |
| D2 | `TASK-DEMO-002` 未清洗 Dify 测试智能体接入 | Chatflow streaming SSE、官方两级引用、unverified、Provider 会话、DifyTest UI 与 smoke | done | 独立 Review 通过且 P0-P3 无新增 findings；未清洗结果仍不得升级为正式结论，已暴露测试凭据需在 Dify 侧轮换 |
| D3 | `TASK-DEMO-003` Dify 中心化编排契约与业务工具桥接 | QueryPlan、AssistantPayload、业务工具/ResultRef 边界、opaque user、Fake 结构化结果视图 | done | 独立 Review 通过，P0/P1/P2 无新增 finding，唯一 bundle 记录 P3 已关闭；不实现真实公式/工作簿，真实 Dify 编排仍需企业网络可达的 FastAPI HTTPS 地址、工具鉴权和后续确定性评分任务 |
| 2 | `TASK-002` contracts v1 | 状态枚举、Conversation/Message、ParsedQuery、AgentRouter、Dify、Evidence、Formula/ScoreResult 契约和 fixtures | done | 独立复审 `672f796..602ae6e` 通过，无新增 P0-P3；正式 v1 契约、Pydantic/JSON Schema、状态机、fixture 和兼容回归验收完成 |
| 3 | `TASK-003` PostgreSQL 与 repository skeleton | Alembic、租户/身份/会话/任务基础表、PostgreSQL 集成测试 | done | 独立 Review `90f607c..fd63ac3` 通过，无新增 P0-P3；700ms 延迟对抗、真实 PostgreSQL `19/19` 与显式 PostgreSQL 全量 `343/343` 已复验 |
| 4 | `TASK-004` FastAPI API skeleton 与 Fake Gateway | DI、错误模型、OpenAPI、FakeModel/FakeDify、流式事件契约 | done | 最终独立复审 `bcb7d44..fef794b` 通过，无新增 P0-P3；真实 PostgreSQL owner/exhausted 对抗、全量门禁与 8021 双进程重启均复验通过 |
| 5 | `TASK-005` 领导演示级正式 Web 工作台与 PostgreSQL 会话闭环 | formal `/chat`、同源代理、会话管理、202/SSE/polling、刷新与 API 重启恢复 | done | 最终独立 Review 截止 `012bc8f`，无剩余 P0-P3 finding；两轮 remediation 已关闭 |
| 6 | `TASK-005A` 正式 Dify 资产冻结与最小 HTTPS 工具入口基础 | 唯一 Dataset/Chatflow 登记、最小七工具入口、离线 OpenAPI、发布/回滚清单 | done | 独立 Review 截止 `09230dc`，无剩余 P0-P3 finding；七工具 loopback 入口、硬超时、离线 OpenAPI 和回滚边界验收完成 |
| 7 | `TASK-005B` `basic_qa`、金标与首个确定性评分纵向切片 | 28 条金标、精确 Evidence、已批准工作簿样例的确定性评分与正式 Web | done | 最终独立 Review 无剩余 P0–P2；只授权 AG23 基础档位，AI23 和其它公式未执行 |
| 8 | `TASK-005C` 正式 Dify Chatflow 编排与 Gateway 接入 | 自然语言解析、知识检索、七工具路由、流式响应、审计、权限裁剪与 formal Web 闭环 | done | 最终独立复审截止 `aa067f0`，无剩余 P0-P3；企业 Chatflow 已发布，真实知识问答与 CN5C `score_query` → PostgreSQL → formal Web 闭环通过。同卡片真实四阶段进度、丰富业务回答、失败恢复和确定性公开分析摘要均已浏览器验收 |
| 9 | `TASK-COLLAB-001` 企业 GitLab 协作基线 | Private 项目、受保护 main、MR/CI、CODEOWNERS、双人 Codex onboarding 与上下文迁移 | done | MR !1 已合并，独立复审无剩余 P0-P3；企业实例无 Shared/Group Runner 的基础设施缺口已登记 |
| 10 | `TASK-011A` 企业飞书 MVP 通道 | 企业自建应用、长连接单聊/群聊 @、formal API 复用、知识问答与 AG23、卡片进度/结果、幂等与审计 | done | 最终独立 Review 范围 `ea1b7b9..f6fc236`，P0-P3 均为 0；A1-A14、真实内部群 AG23 同卡绿色结果、企业 Dify 到临时入口、严格 stopped 判定、回滚与本地清零均已验收 |
| 10A | `TASK-011B` 本机测试库飞书公开 S1 principal bootstrap | 固定本机测试库 synthetic S1 tenant/user/role/scope/grant；单事务唯一授权证明 | in_progress | 下游受控 onboarding/provision/Tool ingress 已证明唯一 active public-S1 映射可用，不再阻塞 TASK-011A；子任务自身的真实 bootstrap 归档证据仍待单独收口，不得扩大到 S2 或 production directory |
| 10B | `TASK-011C` 飞书 15 分钟领导演示运维切片 | 固定 900 秒 E2E 代次、一命令前台监督/回滚、Dify URL 拼接回归门禁 | review | 离线实现与自查已完成；只补演示运维，不回退 TASK-011A 完成状态，真实飞书/Dify 复测由独立 Review 执行 |
| 10C | `TASK-011D` 三源检索与智能分析回答升级 | PostgreSQL 已有确定结果、唯一正式 Dataset 与公开网络三源并行；智能顾问回答及 Web/飞书同源投影 | review | Round 2 代码最新增量 `a96b965..a970202` 已独立复审通过，P0-P3 均为 0；真实 PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、未发布 Chatflow streaming/formal lifecycle 与幂等重放证据仍 open；未发布外部系统，禁止启动 Round 3 |
| 10D | `TASK-011E` 飞书富展示与公开推理轨迹 | 默认公开分析过程、事实/推断/假设边界、Markdown/table/chart 渐进增强、30KB 与同卡降级 | ready | 契约已在包含 TASK-011D 最新通过代码的 HEAD `a752d2f` 上冻结；Round 1 仅允许独立分支离线投影/Fake，尚未派发。已冻结客户端 7.20、共享卡 14 天、table/chart/Markdown 数量、根层级、`page_size`、`element_id` 和 10 次/秒门禁；chart 默认关闭，雷达图 candidate_disabled，真实组件联调须等待 Round 1 独立 Review |
| 11 | `TASK-006` M0 集成验收 | Fake 全回归、真实 POC 证据、限制清单、M1 输入 | todo | TASK-011D 真实受控联调门禁与 TASK-011E 独立切片优先完成；TASK-006 不在本次交接合并中启动 |
| P1 | `TASK-MYSQL8-PHASE1-POC` MySQL 8.0 兼容性验证 | 独立 MySQL migration、Async driver、UUID/JSON/锁/upsert/UTC/最小权限实证 | done | 仅本机隔离 8.0.44；GiST/排他约束、PL/pgSQL trigger、advisory lock 与完整 repository 迁移仍未批准 |
| P2 | `TASK-MYSQL8-PHASE2-REPOSITORIES` MySQL 受控 Repository 子集 | tenant/user CRUD、queued-job upsert/claim、READ COMMITTED、独立 migration 和双消费者回归 | done | 未接入正式 runtime；lease reclaim/fencing、JSON path、advisory/GiST/trigger 及其余 repository 仍待单独契约 |
| P2B | `TASK-MYSQL8-PHASE2B-DUAL-RUN` 双跑与 Job 低风险扩展 | 本机 PostgreSQL/MySQL 同一 portable contract；job owner JSON、lease fence、heartbeat/finish | done | Conversation/评分/Feishu/Dify 仍受 trigger/事实链约束；未授权 Phase 3 或公司 UAT |
| P2C | `TASK-MYSQL8-PHASE2C-LOW-RISK-REPOSITORIES` Conversation/Message 低风险扩展 | 独立 MySQL CRUD、JSON、UTC、owner/scope 收窄、乐观锁、稳定分页与真实双跑 | done | 评分、Dify 与 Feishu 的完整 Repository 均与 trigger/advisory/事实不变量耦合；进入 Phase 3 前须设计评审，不得接入正式 runtime 或公司 UAT |

外部阻塞不影响顺序 1 至 5；它们必须先用 FakeProvider 形成可重复本地闭环。真实 Dify/TranAI 未到位时，M0 只能标记“本地契约与模拟链路完成”。

## 6. M1-M4 工作包映射

- M1：沿用正式稿 TASK-006 至 TASK-011、TASK-018，并加入 Dify 文档到项目 Evidence 的映射与权限校验。
- M2：沿用 TASK-012、TASK-013，优先完成真实工作簿画像、MeasurementResult、数据质量和确定性评分纵向切片。
- M3：沿用 TASK-014 至 TASK-017，并补齐持久 Workflow、Review/Report、备份恢复和干净环境演练。
- M4：集中解决正式资料、身份、角色、金标、报告模板、内网运行和验收证据。

## 7. 关键路径与门禁

```text
TASK-000 -> TASK-001 -> TASK-002 -> TASK-003 -> TASK-004 -> TASK-005
  -> TASK-005A/B/C -> M0 验收
  -> TestRun/LabResultPackage -> MeasurementResult/DataQuality
  -> Formula DSL/ScoreResult -> Review/Comparison/Jira/Report
  -> 迁移演练 -> 内网试点
```

TASK-003 PostgreSQL 与 repository skeleton 已关闭；TASK-004 formal local_mvp API、PostgreSQL 会话/消息命令、恢复语义和 OpenAPI 已通过最终独立 Review并关闭。TASK-005 已把 Web 切换到 formal OpenAPI、同源代理和 PostgreSQL 权威会话链，并于 `012bc8f` 通过最终独立 Review后关闭；TASK-005A 已由独立 Review截止 `09230dc` 确认无剩余 P0-P3 finding并关闭。TASK-005B 已于 2026-08-10 通过最终独立 Review并关闭：当前 Dataset 的资料已经部门审批，可作为正式知识使用；首个纵向切片只执行已批准工作簿 AG23 基础档位，所有结果均说明不含未具备变量的扣分项，不扩展声称整个工作簿、全部公式或正式评分体系已经完成。TASK-005C 已于 2026-08-10 通过截止 `aa067f0` 的最终独立复审并关闭：企业 Chatflow 已发布并真实贯通唯一 Dataset 知识问答、临时 HTTPS 工具、PostgreSQL 确定性评分和 formal Web；CN5C 基础档位两轮 100/100 与计算边界已在浏览器验证，同一卡片阶段进度和丰富业务回答通过验收。TASK-COLLAB-001 已通过企业 GitLab 受保护 MR 与独立复审关闭。TASK-011A 已以受控真实单聊知识问答、内部群原生明确 @ 的 AG23、同卡进度/绿色结果、企业 Dify 到临时入口、幂等/审计、严格 stopped 判定与回滚证据满足 A1-A14，并由最终独立 Review 在 `ea1b7b9..f6fc236` 范围确认 P0-P3 均为 0 后关闭。下一项是 TASK-006 M0 集成验收的规划与契约冻结，本轮不自行启动。后续高优先级门禁包括固定企业 HTTPS 工具入口、Dify 检索质量与凭据轮换、TranAI 模型与网络，以及评分切片之外公式的逐项批准。

受控正式编排预演的新增门禁：先完成 TASK-DEMO-003 的离线契约桥接；Dify HTTP 节点调用 FastAPI 前必须具备企业网络可达的 HTTPS 地址和服务端鉴权；规则清洗产物必须让 Dify 规则卡与确定性规则注册表同源；没有经专家确认的公式族时，只能演示结构化查询与 Fake 结果视图，不能生成或宣称正式分数。

## 8. 进度规则

- `todo`：未冻结；`ready`：依赖满足；`in_progress`：正在实施；`review`：等待净上下文审查；`blocked_external`：仅缺外部账号/业务输入；`done`：DoD 全部通过。
- 同一时刻本地工作区只允许一个编码任务为 `in_progress`。建立 Git 后，互不重叠的任务才可在独立 worktree 中并行。
- 每个任务结束更新本文件的状态、验收证据、风险和下一任务；里程碑结束形成阶段评审记录。

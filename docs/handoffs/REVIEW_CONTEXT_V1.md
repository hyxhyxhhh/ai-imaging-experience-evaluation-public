# Review / 规划角色上下文 v1

版本日期：2026-08-17
适用阶段：TASK-011A 已关闭；TASK-011D Round 2 代码独立复审已通过、真实受控联调门禁仍 open；TASK-011E 契约已在最新通过 HEAD 冻结、尚未派发 Round 1

## 角色

本对话负责业务澄清、方案设计、Dify/飞书等企业页面配置、任务冻结、独立 Review、验收与下一任务派发。默认只审查开发对话提交的明确 Git 范围，不直接修改其任务代码；外部平台需要人工操作时要给出可执行步骤，不得长期静默等待。

## 用户优先级与合作方式

1. 领导只有对产品形成实际体感后才会继续支持，企业飞书接入已经被用户确认提升为第一业务优先级。
2. 当前交接顺序为：合并 TASK-011A/TASK-011D/TASK-011E 契约 → 关闭 TASK-011D 真实受控联调门禁 → TASK-011E Round 1 离线实现与独立 Review → 受控飞书/Dify 验证；不得提前启动 TASK-011D Round 3。
3. 用户与同事都使用 Codex。两人各自独立 clone、独立 PostgreSQL 和本机配置；一个 TASK 一个 `codex/*` 分支和一个 MR。
4. 实施与 Review 必须使用不同 Codex 对话。Review 输出 P0-P3；P0/P1 必须清零，P2 修复或登记后才允许合并。
5. 用户授权在明确范围内自主处理外部联调和可逆配置，但不得私自扩大公网暴露、泄露凭据或修改未批准的业务公式。

## 已完成事实

- TASK-001 至 TASK-005C 已完成并通过独立复审。
- 正式 Web 已使用 PostgreSQL Conversation/Message/Job/事件事实，支持刷新与 API 重启恢复。
- 企业 Dify Chatflow 已发布并接入 formal Gateway；唯一 Dataset 的资料虽未清洗，但已通过部门审批，可作为正式知识使用。
- Dify 负责自然语言理解、检索、解释和受控路由；FastAPI/PostgreSQL 仍是确定性业务与分数事实源。
- 当前首个正式计算切片仅执行批准工作簿的 AG23 基础档位；AI23 与其它公式未批准执行，不能声称完整 KEI/KEP 或最终总分。
- Web 已具备同一消息卡片内的理解、检索、校验、组织四阶段进度，以及完成后的动态回答展开；不公开模型私有思维链，只公开服务端受控分析摘要。
- TASK-COLLAB-001 已创建企业 Private GitLab 群组/项目，并增加 CI、MR 模板、CODEOWNERS 与双人 Codex 手册。企业实例为 GitLab CE 11.4.6，当前没有 Shared/Group Runner，SSH 22 端口不可达且 Web/Clone 只有 HTTP。
- TASK-011A 已在最终独立 Review 范围 `ea1b7b9..f6fc236` 内确认 P0-P3 均为 0，A1-A14 满足并关闭；
  TASK-011B 可继续单独归档，但不再阻塞 TASK-011A。
- TASK-011D 使用基线 `752a0f6` 与规划来源 `58815c8` 实施三源智能回答；旧 TASK-011B 内容必须保持不变。
  Round 1 只允许离线契约/Fake/只读结果检索/双端同源投影和目标蓝图，不进入真实联调或发布。
- TASK-011D 首轮 Review 的 P0=0、P1=6、P2=3；开发提交必须逐项关闭、通过全量门禁并把分支历史整理为
  从 `752a0f6` 出发的干净提交后再复审。复审仍不得启动 Round 2、读取 profile 或访问真实外部系统。
- remediation commit `da3ddee` 的第二次独立 Review 门禁通过，但对抗复现仍有 P1=2、P2=1：有效相关结果
  分页的 total/snapshot/密集过滤/N+1 未闭合；50-case 仅执行 7 个唯一问题/行为 fixture；显式空或多 Dataset
  配置不符合唯一正式 Dataset 边界。已退回同一开发对话，仍禁止启动 Round 2。
- 二次 remediation `da3ddee..843f092` 已完成精确范围独立复审：P0-P3 均为 0；定向 117 passed / 3 skipped，
  全量 1324 passed / 104 skipped，ruff、mypy、Web lint/test/build、exporter、diff-check 与额外 LRU/TTL/共享
  store 续页探针均通过。真实 PostgreSQL profile/query plan、正式共享 store 和真实 Provider 仍保持登记限制，
  TASK-011D Round 2 在 2026-08-14 经用户授权仅启动外部安全脚手架：新建隔离 Dify 未发布草稿，关闭 memory/retry，
  写入安全提示并绑定 `advisor-draft.v1`；三路真实节点、Provider/adapter/profile/smoke 均未完成，既有正式流程未修改。
- TASK-011D Round 2 随后已完成 provider-neutral adapter、正式 dispatcher/persistence、server exact-bind/rebuild、
  single-worker 门禁、版本化契约和对抗测试；最新增量 `a96b965..a970202` 独立 Review 为 P0-P3=0。2026-08-17
  在未读取 profile/凭据、未联网的默认离线环境复跑全量门禁：1541 passed / 105 skipped，Ruff、mypy 79 files、
  Web lint、57 tests、build 均通过。真实 PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、未发布 Chatflow
  streaming/formal lifecycle 与相同 idempotency key 第二次 dispatcher 无工作仍是 P1-4 外部门禁；它们未关闭前
  不得发布或启动 Round 3。
- 用户批准新增飞书富展示与公开推理轨迹，后继编号暂定独立 `TASK-011E`，不得覆盖历史 TASK-011B 或混入
  TASK-011D remediation。最终卡默认展示可公开分析过程，按事实/推断/假设/排除项/建议/不确定性标注并绑定
  当前 turn 公开依据；模型不得输出 card JSON/chart_spec 或隐藏思维链。Markdown 表优先，原生 table/chart 受
  server capability、30KB、同卡更新、客户端兼容与降级门禁；雷达图默认 candidate_disabled。规划阶段已完成，
  契约现已在包含 TASK-011D Round 2 最新通过代码的 HEAD `a752d2f0b9d474e5a9fd16432072cd5d9ec00faa` 上冻结，尚未派发
  实现。飞书官方调研已冻结客户端 7.20、共享卡/14 天、table/Markdown/chart 数量、根层级、`page_size`、
  `element_id` 和 10 次/秒门禁；最小应用身份消息与 CardKit 权限已开通且免审。外部页面状态不算仓库证据。

## TASK-011A 已验收方案（历史）

飞书 MVP 优先采用企业自建应用与长连接事件接收，不以只能被动回复的简单 webhook 机器人作为主方案。飞书只是新的交互通道，复用现有 formal API、PostgreSQL、Dify Chatflow、确定性评分与公开进度事件：

```text
飞书用户消息
  → 事件验签 / message_id 幂等 / 用户身份映射
  → formal Conversation + Command
  → Dify / PostgreSQL 现有业务链
  → 飞书消息或卡片阶段更新
  → 最终回答、结果摘要、受控引用与可追踪 ID
```

首个纵向切片应让用户在飞书完成：自然语言提问、看到处理中状态、获得知识问答或 AG23 基础档位结果、收到来源/边界说明；同一 `message_id` 重放不能生成重复命令或重复回答。Web 与飞书必须引用同一 PostgreSQL 事实，不允许通道各算一套。

## Review 重点

- 飞书应用权限最小化，App ID/Secret/Verification Token/Encrypt Key 只存在服务端受控配置。
- 长连接重连、乱序、重复投递、超时、撤回和发送失败有确定性语义。
- 企业飞书用户与本项目 tenant/user/scope/classification 映射不能由客户端伪造。
- 进度卡片只展示已持久化公开事件；最终结果从 PostgreSQL snapshot 重建。
- 模型私有思维过程、Prompt、原始 Provider 响应和受限资料正文不得进入飞书消息或日志。
- 默认测试必须零飞书网络；真实联调使用显式 profile，并保留可撤销/可轮换配置。

## 下一步

先在受控 Review 环境关闭 TASK-011D P1-4：真实 PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、未发布
Chatflow streaming、formal lifecycle、相同 idempotency key 第二次 dispatcher 无工作；artifact 只保存固定状态、
错误码、hash、计数和 query-plan 结论。代码 Review 已通过不等于该真实门禁关闭，也不授权 Round 3 或发布。
随后从 `a752d2f` 派发 TASK-011E Round 1，严格按 `docs/tasks/TASK-011E.md` 实现离线契约、migration/repository、
server exact-bind、公开 reasoning trace、Markdown 优先受控投影与确定性降级；独立 Review P0/P1=0、P2 修复或登记后，
才进入已授权的受控飞书组件/Dify 验证。TASK-006 不在本次交接中自行启动。未经新任务契约，不改变既有权限、
确定性评分和真实平台边界。

# ADR-0011 三源并行检索与智能分析回答

状态：accepted
日期：2026-08-14
决策人：项目负责人/用户
关联任务：`TASK-011D`

## 背景

TASK-011A 领导演示确认现有知识回答过度受固定模板和“仅复述命中资料”约束，导致回答生硬、缺少综合判断，且对模糊问题不能先提供宏观认知地图。项目负责人进一步确认：回答应同时查询已有确定分数、内部知识库和公开网络资料；三类相关结果均交给模型综合分析，必要时同时展示给提问人判断；每个问答轮次都尝试联网，不再设置“是否需要联网”的模型判断步骤。

## 决策

1. 新回答定位从“知识解释器”升级为“影像体验智能顾问”。模型可综合、比较、推断、提出假设、给出专业建议并引导下一步，不再受固定五段式约束，也不因知识库零命中而只返回资料不足。
2. 每个实质问答轮次固定并行执行三路只读检索：
   - PostgreSQL 中已有且可见的确定结果/分数；
   - 唯一正式 Dify Dataset；
   - 公开网络搜索。
   不增加“是否联网”分类或条件分支。外部搜索失败或超时属于可见来源状态，不阻塞其它两路完成回答。
3. 模型接收三类规范化证据后生成一份自然回答。回答应优先直接回应问题，并按需要给出综合分析、矛盾比较、可能原因、建议和后续问题；不得把检索片段逐条改写成固定模板。
4. 已有确定结果由服务端只读检索接口返回。模型可以选择、比较和解释这些结果，但不写回或重算原始确定结果。相关记录全部进入可审计结果集合；受上下文上限影响时，模型接收有界集合及服务端摘要，完整集合通过结果引用分页查看，不静默丢弃。
5. 内部知识引用、数据库结果引用和网络来源使用不同来源类型。模型可以给出自己的推荐判断；来源冲突时同时保留冲突依据，让用户看到模型判断及其它候选结论。
6. 既有 `query-plan.v1`、`formal-chat-output.v1` 和 TASK-011A 三分支拓扑不直接原位放宽。TASK-011D 使用版本化新契约和可回滚编排 profile，旧发布版本保留为一键回滚路径。
7. 评分、报告和数据库事实的新增/修改仍由现有业务能力负责；本 ADR 批准模型分析已有确定结果，不批准模型写库、改变确定结果或把自由文本保存为新的正式分数。

### Round 2 实现细化

Round 2 采用服务端两阶段边界：服务端先并行准备三源 evidence 并保留完整 locator，未发布 Chatflow 只接收
`advisor-model-input.v1`、只生成 `advisor-draft.v1`，随后服务端按当前 tenant/user/scopes/turn 的准备快照
exact-bind 并重建 Citation、URL、resultRef 与 collectionRef。Dify 不接收完整 `TriSourceEvidence`，也不复用
跨轮 provider conversation；streaming/blocking 均为单次 POST 且不得互相 fallback 或隐式 retry。

真实 Dataset retrieval 与公开搜索使用 provider-neutral、版本化 HTTPS contract，由显式 profile 注入唯一 Dataset
和 endpoint；仓库不猜测或固化外部标识。默认测试保持 Fake/离线。Round 2 的 collection snapshot 使用应用级
TTL/LRU store 并固定单 worker 部署门禁；多 worker 上线前必须先引入共享协调存储，不能静默退回 gateway 私有
store。环境 worker 声明、显式启动参数和 PostgreSQL advisory lock 共同实施单 worker 边界。
knowledge/public-search wire response 是完整的 bounded top-N，严格要求 `totalCount == len(items)`；
Round 2 不声称存在无法消费的 Provider continuation cursor。

## 回答模式

模型根据每轮问题的明确程度和用户表达自适应组织回答，但不改变三源必查原则：

- 专业直答：明确指标、标准、结果问题先直接回答；
- 深度分析：解释原因、影响、对比和建议；
- 宏观导览：模糊问题先给认知地图和可深入方向，再提出可选追问；
- 正式操作：现有业务工具可额外执行，但三源检索仍并行提供背景和对照。

用户可用“直接回答”“详细分析”“帮我梳理”“给领导看的版本”等自然语言覆盖默认表达方式。

## 影响

- 新增三源查询结果、来源状态、冲突和外部引用契约；
- 新增 PostgreSQL 确定结果只读检索能力，不复用写路径；
- 新增可替换的外部搜索 Gateway、离线 Fake 和显式真实 profile；
- 服务端从互斥知识/业务回答升级为三源并行汇聚；Dify 仅消费 locator-free 预算输入并统一生成 Draft，正式业务工具作为可选第四路；
- 飞书和 Web 继续消费同一 formal API 与 PostgreSQL 会话事实，不各自生成答案；
- 每轮联网增加延迟和调用成本，使用并行、超时、缓存和有界结果控制体验；
- 不显示私有思维链，只展示整理后的分析、判断依据和建议。

## 回滚

关闭 TASK-011D 编排 profile，恢复 TASK-011A 已发布 Chatflow、旧 adapter 与旧回答契约。保留新增只读接口和审计记录但不再调用；不删除 PostgreSQL 事实、Dify Dataset 或飞书会话记录。

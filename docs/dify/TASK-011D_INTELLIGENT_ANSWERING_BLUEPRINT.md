# TASK-011D 三源智能回答目标蓝图

本文件描述 Round 2 仓库接线目标，不代表企业 Dify 草稿已发布。机器可审查蓝图位于
`docs/dify/contracts/task011d/task011d-intelligent-answering-blueprint.json`，Prompt artifact 位于
`docs/dify/prompts/task011d-intelligent-advisor.md`。

首次执行的实质知识、分析或正式操作轮次从服务端当前 turn 开始，经过确定性问题/偏好解析和公开搜索净化后，
固定并行执行 PostgreSQL 已有确定结果只读检索、唯一正式 Dataset 检索和公开网络搜索。三个分支各自拥有独立
timeout；失败只改变该路 source status，不取消兄弟分支。幂等重放读取已签发 snapshot，不再次联网。

汇聚节点把 Provider/Dataset 内容当作不可信数据，执行规范化、prompt-injection 拒绝、去重、冲突检测、完整
集合计数和模型上下文预算。模型只能返回当前 turn 的 evidence ID；最终 Citation、URL、resultRef 和
collectionRef 由服务端按 tenant、turn 和权限重建。Web 与飞书再从同一个已校验 turn snapshot 投影。

默认测试仍使用 Round 1 Fake/离线路径。只有 `task011d_round2` 显式受控 profile 才装配 PostgreSQL 只读
selector、唯一 Dataset 的 controlled retrieval adapter、公开网络 adapter 和 memory-disabled advisor Chatflow。
真实标识与凭据只由运行环境注入，不写入蓝图、Schema、日志或验收证据。
controlled knowledge/public-search 响应就是本轮完整的 bounded top-N：`totalCount == len(items)`
且每路最多 20 项；Round 2 不合成无法续读的 Provider cursor。

Round 2 采用“服务端准备证据 → Chatflow 只生成 `advisor-draft.v1` → 服务端 exact-bind”的两阶段边界。
机器蓝图将每个节点标记为 `server` 或 `dify-unpublished`；PostgreSQL、Dataset、公网、规范化与引用
重建全部属于服务端，Dify 子图只含 input validator、LLM 和 structured output 三个节点，不许再次
访问 PostgreSQL、Dataset 或公网。
发给模型的唯一业务输入是 locator-free `advisor-model-input.v1`；streaming 与 blocking 响应均须严格验证为同一
Draft 契约，且一次请求不做模式 fallback 或隐式 retry。blocking 在真实 profile 中还必须经过独立的
contract-confirmed 门禁；MockTransport 通过不代表外层协议已确认。完整 evidence、URL、resultRef、collectionRef 和 cursor
始终留在服务端。正式消息只持久化已校验 projection；Provider trace 仅用于完成本轮 dispatch fence，不进入公共
projection。

Streaming 只接受唯一 `workflow_finished` 且 `data.status=succeeded`；可选 `data.error` 缺省、null 或空串表示
无错误，失败、停止、非空错误、截断流和任何 `message_replace` 都 fail closed。`message_end` 的 canonical message
ID 可由 `id` 或 `message_id` 提供，至少出现一个且双字段同时出现时必须相等；所有事件中的 task、workflow run、
workflow definition、conversation 与 message 标识必须前后一致。非 `auto` 回答偏好由服务端固定映射 mode。

服务端在 `TriSourceEvidence` 中完整保留最多 50 个规范化冲突；仅把 evidence refs 全部位于当前模型上下文的
冲突按规范顺序预算前 20 个送入模型。模型输入、服务端 Answer/Projection 与持久 turn 共用并重验
`total/included/omitted/truncated/reason`，不得把 21..50 个合法冲突变成不可完成状态或静默隐藏省略量。Draft
必须完整返回当前预算 conflict ID 集合并保持每项 `evidenceRefs` 的服务端顺序，服务端再补齐冲突双方 Citation。

collection snapshot 由应用级 TTL/LRU store 在各 PostgreSQL gateway 间共享，turn/preparation store 同样有界并在
完成后清理 preparation。当前受支持部署固定单进程单 worker；启动器显式 `workers=1`，并在
运行期持有唯一 PostgreSQL advisory lock，从其它启动器启动的第二个 worker 也会拒绝。TTL/LRU 淘汰、进程
重启或错误实例导致 store miss 时分页 fail closed，不重新扫描并伪装旧 snapshot。

本轮不修改 Dataset、知识内容或既有确定分数，不发布 Dify/飞书，也不启动 TASK-011E/Round 3。回滚关闭新
profile 后继续使用 TASK-011A 已验证链路。

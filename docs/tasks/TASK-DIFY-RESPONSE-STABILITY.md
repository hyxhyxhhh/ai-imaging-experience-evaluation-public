# TASK-DIFY-RESPONSE-STABILITY — 知识问答终态稳定性治理

状态：in_progress

## 目标

基于 UAT、飞书、Dify Trace、Runtime 与公司 MySQL 中本项目正式事实，修复真实知识问答被错误显示为
“处理未完成”的共性技术原因，并冻结以下确定性终态边界：

- 有可靠正式依据：`success`，正常回答；
- 正式依据不足：`insufficient_data`，正常说明资料不足；
- 正式证据冲突：`conflict`，明确提示冲突及待确认事项；
- 只有技术异常：`failed`，才显示“处理未完成”。

知识不足、检索空、部分证据和证据冲突均不得被机械转换为技术失败；真正技术异常也不得伪装为资料不足。

## 冻结基线

- Feishu outbound 的 projection claim、SKIP LOCKED、projector/dispatcher 解耦与双 replica 语义不变；
- `answer.completed -> Feishu final` 的 UAT 基线为 `2.33~4.01 s`；
- `general_qa + ok -> uiView=text` 与 meta/help 绕过 RAG 保持不变；
- `formal-chat-output.v1`、公司 MySQL Runtime、UoW、幂等、lease/fencing 不放宽；
- 不恢复 PostgreSQL fallback，不新增 trigger/stored procedure，不修改公司 MySQL Schema。

## 范围

1. 建立真实“处理未完成”样本集，至少覆盖用户指定的五类历史问题及近期其它真实失败；
2. 对每个样本定位首个异常节点，记录 stage、reason、internal code、Trace/Request、重试性和用户 UI；
3. 审计 Node 12、Dify Adapter、dispatcher、turn/job 持久化与 Feishu 投影的终态转换；
4. 修复覆盖面最大的共性映射/验证问题，不为单个题目硬编码答案、数值或来源；
5. 建立不少于 30 个问题的稳定性集，覆盖 success/insufficient_data/conflict/failed、部分证据、
   citation 有无、retrieval empty、多子问题和重复问法；
6. 本地与 Dify 受控验证通过后发布非生产 UAT，并完成飞书私聊、群聊、重复提问和一轮双用户并发。

## 非范围

- Node 01/Node 11 单请求性能优化、模型替换或为了降低耗时改 Prompt；
- General Fallback、大规模 RAG Top-K/threshold/知识库重构或知识补充；
- “资料存在但未召回”的召回质量修复；此类仅登记为后续 Knowledge/RAG Retrieval Issue；
- Feishu outbound 架构、数据库 Schema、PaaS 基础架构和 Production。

## 必测用例

- `KEP得分是怎么计算的？`
- `基础体验和基础画质的权重是多少？`
- 上述两个问题合并询问；
- `什么是影像体验评测？`
- `为什么人像大师拍后预览帧率标准与普通模式不同？`
- `人像大师拍后预览帧率标准是多少？`
- `打分等级是怎么划分的？`
- 一个正式知识库明确无答案的问题；
- retrieval empty、部分 evidence、conflict、citation 有/无、Node/Provider/timeout/持久化技术异常；
- 同一问题重复至少三次，正式 evidence 与权限不变时终态必须一致。

## 验收

- 每条真实失败都有可追溯的首个异常节点和分类；
- 30+ 稳定性问题全部确定落入 success/insufficient_data/conflict/failed，无无法解释的随机失败；
- Node 12 与 Runtime 的 intent/status/uiView/resultRef/citation 映射完全确定；
- formal contract、Citation/evidence、Runtime、MySQL、Dify、Feishu 回归和质量门禁通过；
- UAT 私聊、群聊、重复问法与双用户抽验通过，Feishu outbound 秒级基线不回退。

## 回滚

保留当前已发布 Dify 版本作为回滚点。任何修改若导致正式事实、Citation、formal envelope、
conflict/insufficient 边界或 Feishu 链路回归，立即回滚到该已发布版本；代码仅回退本任务变更，
不得触碰数据库 Schema、Feishu outbound 或历史 migration。

## 当前证据

- 当前工作区中单请求性能切片及已发布同源门禁继续作为冻结基线；未发布的来源别名实验已从本地实现撤回，
  并登记为后续 Knowledge/RAG Retrieval Issue，不纳入本任务。
- Jenkins/GitOps credential masking、历史日志清理和凭据轮换继续为已知安全待办，本任务不读取、复制或
  回显任何 Secret，也不把该待办标记为已解决。
- 2026-08-24 公司 MySQL 近 30 天正式失败事实中，`DIFY_CITATION_REQUIRED` 为最大单类（9/23）；
  对应 Dify Trace 的 `10_正式知识检索` 已返回正式资源且 `12_知识输出封装` 返回 `ok`，但 Node 11 未把
  Node 10 `result` 绑定到 Dify LLM 原生 `context`，导致 `message_end.retriever_resources` 与历史消息
  Citation 为空。Runtime 按正式契约拒绝 `knowledge + ok + 0 citation`，属于 Citation provenance
  丢失，不是 outbound、知识不足或 Runtime 校验过严。
- Node 12 的正式边界冻结为：`supported + evidence -> ok`；`insufficient/retrieval empty -> insufficient`；
  `conflict` 只有在至少两个不同的 `(dataset_id, document_id, segment_id)` 正式证据时成立，重复或单一
  证据只能返回 `insufficient`；输出缺字段、未知字段、非法状态和技术异常仍返回 `failed`。
- 2026-08-24 Dify 草稿受控验证：`turn-stability-002/005/006` 对同一权重问题均为 `ok`，三次均展示
  同一正式文档 Citation；`turn-stability-003` 对知识库无关问题为 `insufficient`；
  `turn-stability-004` 的 meta/help 为 `ok` 且不走知识检索。草稿未出现 `failed` 或 formal envelope
  校验异常，且 Node 11 原生 context 已绑定 Node 10 `result`。
- 发布前本地证据：契约/稳定性/Prompt artifacts `160 passed`；Dify Adapter、dispatch fence 与 smoke
  `56 passed`；正式 MySQL Runtime E2E `8 passed`；`mypy src` 通过。PostgreSQL 真回归的 20 个用例均在
  fixture 建库前因本机 `127.0.0.1:5432` 连接超时而报错，未进入业务断言；该环境可用性问题不通过
  修改 PostgreSQL 代码、migration 或测试规避。
- 2026-08-24 发布后真实飞书私聊：权重问题的 ingress 为 `command_submitted/accepted`，Job
  `succeeded` 且 `attempt=1`，Dify turn `completed`，助手事实为 `rule_query + ok + rule_answer`，含 1 条
  `citation_validated` 正式 Citation；delivery `delivered/final`，全部四次飞书写入 attempt 成功。
  `conversation.answer.completed -> Feishu final` 为约 `2.51 s`，未出现 `DIFY_CITATION_REQUIRED`、
  envelope validation、重复 Job 或重复 final。
- 同一权重问题随后又完成一次私聊和一次群聊：两条 Job 均 `succeeded/attempt=1`，Dify turn 均
  `completed`，助手事实均 `ok + citation_validated`，群聊 `general_qa + text` 且 delivery
  `delivered/final`。三次真实回答文字 hash 可以不同，但都包含相同核心权重事实，并绑定完全相同的
  Dataset/document/segment；私聊与群聊 conversation ID 不同，没有串会话。群聊
  `answer.completed -> Feishu final` 为约 `3.77 s`，3 次 delivery attempt 全部成功。

### 2026-08-25 Node11 私有 handoff 与 Feishu 业务状态治理

- 同一问题 `打分等级是怎么划分的？` 的成功/失败真实 Trace 已逐节点对齐。成功 Node11 原始输出从
  精确状态标记开始并随后给出公开 Markdown；失败原始输出从未闭合 `<think>` 开始，直到 EOF 都没有
  输出状态或公开回答标记。Node12 因此按既有 fail-closed 规则返回 `failed`。Node09、Node10、10A、
  Citation、网络和持久化均不是首个差异点。
- 私有协议收敛为 `knowledge-handoff.v1`：第一行唯一固定机器头
  `[KNOWLEDGE_HANDOFF_V1:<status>]`，第二行起到 EOF 为用户可读 Markdown。该协议没有依赖模型生成的
  结束符；状态头、公开正文和保留标记仍由 Node12 精确 full-match 校验。旧 JSON/双标记只作为回滚
  兼容输入保留，不改变 `formal-chat-output.v1` 公共契约。
- Node11 的模型 reasoning/thinking 模式必须关闭；Prompt 明确禁止 `<think>`、前言、JSON、代码围栏和
  状态头外文本。未闭合 reasoning、未知状态、缺换行、前言和正文内嵌协议头继续确定返回 `failed`。
- Feishu 最终卡片不再用平台 delivery 成功代替业务成功。授权快照携带正式
  `assistantPayload.status`：`ok` 显示成功结果；`insufficient/conflict` 显示正常受控业务结果；`failed`
  使用红色 `处理未完成`。delivery `succeeded` 仍只表示消息已成功发送。
- 本地定向证据：Node12、Prompt/blueprint artifacts 与 Feishu outbound 共 `99 passed`；10 次相同最小
  handoff 的确定性测试为 `10/10`；正式 MySQL Feishu Repository 为 `22 passed`。PostgreSQL Feishu
  回归在 fixture 建库前因受控 PostgreSQL profile 连接超时而报错，未进入业务断言，未通过修改
  PostgreSQL 代码或 migration 规避。
- Dify 草稿用正式 query envelope 连续运行 `打分等级是怎么划分的？` 共 10 次，10 次均得到合法 `ok`
  formal envelope；definition、relation、formula、list、comparison、explanation 与未参与修复设计的
  holdout 均得到合法业务状态，未出现随机 `failed`。草稿已发布；飞书私聊/群聊与失败卡 UAT 结果待
  Runtime 卡片状态代码发布后补录。

# ADR-0009 正式 Dify Chatflow 与临时 HTTPS 工具桥

状态：accepted

日期：2026-08-10

## 背景

TASK-005A 已提供安全的独立七工具入口，TASK-005B 已提供 PostgreSQL 权威基础档位能力，但企业 Dify 无法访问本机 `127.0.0.1`。正式 Web 当前仍由本地确定性关键词 facade 识别评分意图，不符合 ADR-0003 的“Dify 内一次结构化语义解析”目标。企业现阶段也没有已确认的长期 HTTPS 服务地址。

## 决策

1. 新增显式正式 Dify profile，把原始问题和受控页面上下文直接发送到企业 Chatflow，不在 FastAPI 内预先执行 ModelGateway 或关键词意图分类。
2. Chatflow 只做一次 `query-plan.v1` 语义解析，随后使用企业页面实际提供的确定性校验、条件分支、知识检索、HTTP 工具、解释和 Direct Reply 节点。Dify Code 不保存或复制业务公式，不计算正式分数。
3. 七工具是 Dify 获取业务事实的唯一通道。五项已实现能力使用 TASK-005B PostgreSQL gateway；`run_analyze` 和 `report_facts` 返回 `insufficient`。
4. 企业真实 Chatflow 没有 End 输出节点，`workflow_finished.data.outputs` 只提供字符串字段 `answer`。正式草稿采用知识/业务/澄清三个互斥 Direct Reply 出口，不使用额外变量聚合；单次运行只能执行一个出口。三者必须输出相同的 `formal-chat-output.v1` JSON 字符串，顶层仅允许 `schemaVersion/assistantPayload/publicAnswer`；Adapter 限长后只解析一次并用 `extra=forbid` 契约校验。任意 node/tool output 或自由 LLM JSON 都不能直接驱动 Web。
5. `QueryPlan` 不含 `turnRef`，LLM 不得生成或回显该权威标识。Dify 确定性代码只从 FastAPI 生成的 query envelope 提取 `turnRef`，并原样用于工具请求和最终 `assistantPayload`。
6. Dify Citation 只来自目标 Dataset 的 `retriever_resources`；工具 Evidence 使用独立契约。命中可定位的目标 Dataset 是已审批正式知识依据，不沿用 legacy `unverified` 产品语义。
7. 带 `resultRef` 的公开正文和卡片由 FastAPI 根据当前 PostgreSQL snapshot 生成；Dify `publicAnswer` 不能覆盖数字、Evidence、规则版本或限制。
8. 企业长期 HTTPS 地址优先。当前 MVP 没有既有地址时，使用官方 `cloudflared` 临时隧道，只转发 `127.0.0.1:8040`。隧道 URL 不进入 Git、聊天、截图或回滚文档；停止隧道或入口即撤销。
9. 工具入口继续使用独立 Bearer，不复用 Dify App Key 或 Web Bearer；formal API、Web、PostgreSQL、docs、OpenAPI、health 和静态文件不进入隧道暴露面。
10. 默认、空配置、legacy 与测试保持零真实网络。显式正式 profile 只有在本地配置、当前 migration、principal 与数据库依赖通过时才建立 durable dispatcher；Dify/Provider readiness 独立决定健康状态和当前调用是否可用，不阻止 dispatcher 在 Provider 暂时不可达时启动并等待恢复。真正未配置或缺少本地依赖时保持 fail closed。
11. 本开发对话只提供仓库实现与可执行 Dify 蓝图；企业页面编排、发布、回滚点核验和 Key 轮换由主 Review/规划对话完成。
12. Prompt/HTTP raw template 中的系统变量使用企业草稿实际可执行的 `{{#sys.query#}}`、`{{#sys.user_id#}}` 语法；节点 `value_selector/query_variable_selector` 才使用 `[start-node-id, "sys.query"]`。不得把两种语法混用。
13. 共享 `query-plan.v1` 保留历史默认值兼容性；正式 Dify 原始输出边界另行要求九个顶层字段以及 `scope/filters/presentation` 全部子字段显式存在。02 Code 节点先按完整原始 JSON fail-closed，再按同一 Pydantic 值域校验。完整知识问题使用空 `missingFields`，不得把“资料/答案未随问题提供”误判为缺参。
14. 企业已发布基线图为 14 个稳定节点 ID 和 13 条边。TASK-011A Round 5B 针对自然问法检索
    鲁棒性，把仓库中的下一版可导出目标蓝图冻结为 15 个节点、14 条边：仅在知识路由与 node10 之间
    新增稳定 `09_知识检索查询准备` Code 节点；02 仍同时完成 envelope 提取和 QueryPlan 校验，工具与
    澄清分支不变。Round 5E 把 09 wire contract 显式升级为 `knowledge-query-preparation.v2`：node10 只
    接收确定性 `retrieval_query`，node11 只回答剥离安全检索元前缀后的 `answer_query`，不再读取 02 的
    原始 `user_query`。蓝图相应升级为 `task005c-chatflow-blueprint.v3`，节点、边与 Dataset 不变。本修订
    不表示企业草稿已修改或发布；精确 ID/title/type/selector/sourceHandle 在确定性 blueprint artifact
    中冻结。
15. comparison 的原始问题含“全部机型/所有机型/全部对象/所有对象”时，02 节点以服务端 envelope 的 `user_query` 为准清空模型产生的 subject 缺参；data_quality 对“这批/全部数据/所有数据/整体数据/当前数据”执行同样归一化。模型不得发明 sentinel subject。
16. formal `conflict` 只表达知识来源冲突：必须为知识 intent、`text`、空 `resultRef/contextUpdates`，并至少绑定两个不同的目标 Dataset Citation。业务工具本阶段不生成 conflict；Dify 自由文本不能选择唯一规则或写入业务数字。
17. 业务成功分支的 `uiView/contextUpdates` 不信任 Provider 回显。FastAPI 依据已绑定的 PostgreSQL `BaseTierResultV1` 重建 `selectedScoreResultId`、`selectedView` 与 `ruleVersionRef`，并清空 run、comparison、upload 等无权字段；业务正文同样只由快照生成。
18. 知识 `insufficient/failed` 即使检索节点返回 top-k resources，也将其视为候选并立即丢弃，不形成 Citation，也不触发 history fallback；知识 `ok/conflict` 才执行引用门禁。业务分支出现 retriever resources 始终失败关闭。
19. revision `0005` 把 turn 关联作为数据库审计事实：初始 INSERT 只能是空 `pending`，仅允许 `pending→dispatching→completed/failed`；终态、身份、消息、命令、结果和 Provider 绑定不可变。匹配 Job 在正向校验时使用 `FOR SHARE`，父 Job/Message 的反向更新触发器阻止并发或事后漂移。
20. 同租户 Provider message ID 唯一；Provider conversation ID 可由同一本地 Conversation 的后续 turn 复用，但不得跨 owner/local Conversation/conversationRef。该检查使用事务级 advisory lock 串行化首次绑定，避免两个本地会话并发接收同一 Provider conversation。
21. dispatcher 的可恢复启动依赖本地配置、数据库、migration 与 principal，而不依赖启动瞬间的 Provider readiness。Provider 暂不可达仍令健康检查返回 503，但 durable dispatcher 已运行；Provider 恢复后无需重启 API 即可消费命令。真正未配置、缺 Engine、旧 migration 或 principal 无效时不得启动。
22. `run_status` 只读取服务端受控页面上下文中的 `activeRunRef`：02 确定性节点用它覆盖模型产生的 `runRef`，缺失时进入澄清；MVP 不接受模型生成的 explicit UUID，即使它看似来自用户文本或当前 command/turn。PostgreSQL 工具还会从当前 command 的权威 `pageContext` 重读并精确比对该值，再校验目标 Job 的 tenant、owner 与 Conversation 并绑定当前 turn。
23. 正式 Chatflow 新完成态必须携带非空 Provider task ID；formal adapter 在保存助手消息前拒绝缺失值，revision `0006_task005c_run_status_task` 在数据库完成态和租户唯一性上再次约束。合法 0005 completed 历史行若 task ID 本来缺失，0006 使用不可由新写入设置的 `provider_task_id_missing_legacy` 审计位保留真实缺失，不伪造 Provider ID；downgrade 恢复 0005 可空语义。
24. 临时 HTTPS 验收使用独立只读 verifier：从忽略的 state 读取地址和 PID但绝不打印，使用故意错误的 Bearer 证明七条 POST 路由可达且不执行能力，并对 health/docs/OpenAPI/formal/Web/任意其它拒绝路径同时执行 GET 与 POST，二者都必须为 404；停止后同一地址必须失效。

## 安全与运行边界

- Dify App Key、工具 token、隧道 URL、数据库 URL、Provider 原始事件和知识正文只存在于受控运行环境；日志只记录脱敏 request/turn/tool/status/error 类型。
- Dify streaming 继续要求 identity 编码、原始字节增量限长、单次 POST、Provider conversation 一致、`agent_thought` 丢弃和 `<think>` 剥离。
- resultRef 必须绑定当前 tenant、owner、conversation、scope、classification、turn、intent 和 capability。旧轮次、跨会话或越权结果不得保存。
- 临时隧道不是部署方案；公司内网试点必须替换为企业批准的固定 HTTPS、凭据托管、访问控制和审计。

## 被否决的替代方案

- 继续由 FastAPI 关键词分类后再调用 Dify：形成双重语义路由，无法覆盖自然语言歧义和多轮上下文。
- 让 Dify LLM/Code 读取规则后计算分数：破坏唯一确定性评分引擎和 PostgreSQL 事实源。
- 隧道转发 formal API 或 Web：扩大暴露面并泄露会话、健康、Schema 与管理能力。
- 把工具 Evidence 当作 Dify Citation：混淆业务事实和知识检索来源。
- 将历史 `dify_test/unverified` 直接升级为正式 profile：历史适配器的产品语义、用户 ID 和校验矩阵不符合当前正式边界。

## 影响与回滚

- 影响 formal runtime/dispatcher、Dify adapter、正式 contracts/OpenAPI、必要的关联持久化、Web 正式状态与测试；不改变 ADR-0008 授权范围。
- 回滚时先停隧道与 8040 ingress、轮换工具 token、由主对话回滚 Dify 发布，再关闭正式 profile。PostgreSQL 已生成的权威事实不因 Dify 回滚而删除。

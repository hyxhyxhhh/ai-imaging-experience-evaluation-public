# Decision Log

## DEC-001 使用 Codex 作为唯一开发 Agent

- 日期：2026-08-04
- 状态：accepted
- 决定：取消 Cursor 账号作为开发门禁。Codex 负责计划、编码、调试、测试、文档、验证和进度台账。
- 原因：公司已提供 Codex 额度，未提供 Cursor 账号。
- 影响：正式稿第 19、22.4、23.4、23.5 节的开发职责按 v1.6 修订执行；TranAI/Dify 业务运行时 Key 与 Codex 开发额度继续严格分离。

## DEC-002 实现与审查分离

- 日期：2026-08-04
- 状态：accepted
- 决定：同一 Codex 可承担实现和审查，但审查必须作为独立 review 任务或新对话，以净上下文重新读取任务、diff 和测试证据；review 阶段先只报告 finding，不静默改代码。
- 原因：在没有第二开发工具的情况下保留质量独立性和可追溯性。
- 影响：任务模板增加实施者、review 运行、finding 和复验记录。

## DEC-003 Git 是 Codex 并行开发前置条件

- 日期：2026-08-04
- 状态：accepted
- 决定：根项目建立 Git 前只允许串行修改；建立 Git 后，每个并行编码任务使用独立分支或 Codex worktree。
- 原因：当前目录不是 Git 仓库，无法可靠审查 diff、回滚或使用 worktree 隔离任务。
- 影响：`TASK-000` 必须先完成根仓库初始化、忽略规则和初始基线提交方案。

## DEC-004 外部服务采用 contract-first + fake-first

- 日期：2026-08-04
- 状态：accepted
- 决定：Dify、TranAI、飞书、Document Mind、OpenSearch 或公司知识服务未拿到真实契约/凭据时，先实现 Pydantic 契约和 FakeProvider；真实 Adapter 不得改变领域接口。
- 原因：把账号审批从本地开发关键路径中移除，同时避免猜测私有接口。
- 影响：真实 POC 单独验收；Fake 链路完成不得宣称外部平台可用。

## DEC-005 保持四个月产品里程碑，重排 M0 开发顺序

- 日期：2026-08-04
- 状态：accepted
- 决定：M0-M4 的业务目标不变；M0 先完成 Codex 治理、根工程、contracts、Fake Gateway 和 Web shell，再接真实 Dify/TranAI。
- 原因：工具变化不应改变领域边界，但必须移除 Cursor 开通门禁并让无账号部分先行。

## DEC-006 未清洗 Dify 测试命中使用 unverified 语义

- 日期：2026-08-04
- 状态：accepted
- 决定：Dify Agent streaming Adapter 只在显式 `dify_test` profile 启用；未清洗知识库命中使用 `unverified`，不得映射为 `success/confirmed`。引用按 dataset/document/segment 稳定派生并受预期 Dataset 限定。
- 原因：真实接口契约已确认，但知识清洗、来源定位和正式发布门禁尚未完成。
- 影响：新增 ADR-0002、Pydantic/OpenAPI/TypeScript 状态、SSE 安全边界、Provider 会话显式传递和本机脱敏 smoke；FakeProvider 默认与正式业务边界不变。

## DEC-007 Dify 测试 Provider 绑定已发布 Chatflow 契约

- 日期：2026-08-05
- 状态：accepted
- 决定：`dify_test` 只接受已确认的 HTTPS Service API Base URL `https://dify-service.example.com/v1`，禁止查询参数并明确拒绝管理页面域名 `https://dify.example.com/v1`；同时要求 `/info.mode=advanced-chat`、retriever resource 启用且 user input form 为空，旧 Agent/basic-chat mode 不再视为已配置或就绪。
- 原因：业务侧把测试应用更新为已发布 Chatflow；Dify 官方契约明确 Chatflow 继续使用 Chat Messages API，`/info` mode 为 `advanced-chat`。
- 影响：Adapter 常量、readiness、README、ADR 和 MockTransport 回归同步绑定 Service API 域名。App ID 不进入请求体，且 `/info` 不返回 App ID；引用采用 SSE `message_end` 优先、精确历史消息兜底的企业官方两级契约。Key 与预期 Dataset 配齐并明确授权后，稳定问题的真实 smoke 已以非空预期 Dataset 引用和 Provider ID 返回退出码 0；凭据仍只允许进入被 Git 忽略的本机 `.env`，不进入仓库、日志、测试或前端。

## DEC-008 Dify 中心化编排，FastAPI 保持唯一确定性评分引擎

- 日期：2026-08-05
- 状态：accepted
- 决定：后续受控正式编排演练由 Dify 对“页面上下文 + 用户自然语言”做一次版本化结构化语义解析、追问和条件路由；新编排 profile 不再在 Dify 前调用独立 ModelGateway。Dify 通过白名单工具调用 FastAPI，FastAPI/业务事实库负责 TestRun、解析、质量校验和唯一确定性评分。Dify 只从 `workflow_finished.data.outputs.assistant_payload` 输出受控 `resultRef/uiView/contextUpdates`，Web 再按 resultRef 读取后端类型化结果；Dify Citation 仍只来自 retriever resources。
- 原因：真实用户围绕整份 TestRun 连续自然语言提问，简化 `ParsedQuery/basic_qa` 无法表达上下文、主体、竞品、阶段、指标、筛选和视图；同时公式数量多、规则版本敏感，不能复制到 Dify Code 节点或交给 LLM 即时计算。
- 影响：新增 ADR-0003 与 TASK-DEMO-003；先冻结 QueryPlan、业务工具、AssistantPayload 和 Web Result 契约，再实现工作簿/评分纵向切片，最后编排并发布真实 Dify。结果契约必须以服务端生成的当前 `turnRef` 绑定来源 capability/query intent，并使用覆盖全部状态的意图—状态—视图—结果—Citation 矩阵；`clarification_required` 仅允许澄清数据，`insufficient/failed` 不得绑定可展示业务结果。Tool Bearer 鉴权同时进入运行时和 OpenAPI。现有 M0/Fake 与 `dify_test/basic_qa` 保留为回归和回滚路径，但明确拒绝编排 payload；该决定不批准任何公式、权重、阈值或正式报告发布。
- 补充：带 `resultRef` 的业务回答不得展示或保存 Dify 自由文本正文/限制说明；FastAPI 必须从已绑定的后端结果快照生成公开文本，确保正文与结果卡使用同一事实。澄清快照只允许 `ClarificationData`，不得携带 `evidenceRefs`。知识回答无业务结果时仍可使用经过 Citation 门禁的 Dify 文本。

## DEC-009 PostgreSQL 事实库与 repository 基线

- 日期：2026-08-06
- 状态：accepted
- 决定：正式业务事实库使用 PostgreSQL 16、SQLAlchemy 2、psycopg 3、Alembic 和异步 Session；所有租户资源显式 `tenant_id`。Schema 只由显式 migration 变更，业务写入与 outbox 同事务，任务以 PostgreSQL 行为事实并用 `FOR UPDATE SKIP LOCKED` 领取；默认 Fake profile 不加载数据库凭据或建立连接。
- 原因：后续 API、持久 Workflow 与审计需要真实验证 PostgreSQL 类型、约束、事务、乐观锁、任务 lease 和租户隔离，SQLite/Redis 或进程内存均不能证明这些语义。
- 影响：新增 ADR-0004 与 TASK-003；首个 revision 仅覆盖 tenant/identity/scope、conversation/message、job/outbox 九张 M0 表。现有 InMemory Demo 不替换，TestRun/评分/报告等业务表不提前创建。

## DEC-010 已审批知识权威性与准备/检索质量分离

- 日期：2026-08-06
- 状态：accepted
- 决定：当前唯一 Dify Dataset 的资料已经部门审批，MVP 契约以 `department_approved` 表达资料权威性；结构化准备程度、检索可用性、来源定位不足和版本冲突使用独立状态表达。formal API/后续 Web 不再把这些资料统一标注为测试、演示或 `unverified`，但只有实际命中预期 Dataset 且来源可定位时才能声称使用已审批正式知识依据。
- 原因：资料是否经业务审批与 RAG 是否清洗充分、召回稳定、定位完整是两个不同事实。把未理想结构化等同于资料不权威会误导用户；把已审批等同于任意检索输出都可靠同样会突破引用门禁。
- 影响：TASK-004 新增版本化知识状态契约和 formal `/system/status`；无命中、定位不足和规则冲突仍分别返回 insufficient/conflict。文档公式、权重、阈值可作为正式规则来源，但任何正式分数仍只能由后续 FastAPI 确定性规则注册表/评分引擎生成。本决定不批准具体公式、权重、阈值或报告发布。

## DEC-011 正式 Web 使用 loopback 同源代理和 PostgreSQL 命令事实

- 日期：2026-08-06
- 状态：accepted
- 决定：TASK-005 正式 Web 只依赖 formal OpenAPI、PostgreSQL Conversation/Message、202 Job 和持久 outbox event。浏览器只访问同源 `/api/v1`；本地 Vite 服务端代理严格限定 loopback formal API，剥离浏览器 Authorization/身份头后从非 `VITE_` 服务端环境注入 local MVP Bearer，缺少凭据时 fail closed。SSE 以 Last-Event-ID 有界重放并由 command polling 补偿，终态后重新读取 PostgreSQL 权威消息。
- 原因：浏览器和构建产物不能持有 Bearer，原生 SSE 又无法安全注入自定义 Authorization；同时 TASK-004 已冻结异步可恢复命令语义，Web 不能退回 legacy 同步 DTO 或把客户端占位当作业务事实。
- 影响：新增 ADR-0006 与 TASK-005；正式界面采用会话侧栏和轻量工作台，不显示 legacy 临时产品标签或伪造知识/评分结果。内网部署需在批准的 Web server/gateway 复现同一代理边界，本决定不批准真实 Dify、评分或公网部署。

## DEC-012 正式 Dify 采用独立最小工具入口

- 日期：2026-08-06
- 状态：accepted
- 决定：企业 Dify 服务端只通过独立、默认关闭、loopback-only 的 FastAPI 入口调用七个白名单 POST 工具。运行入口不挂载 formal/legacy 应用，不提供 CORS、docs、redoc、在线 OpenAPI、健康检查、会话、消息或数据库管理面；工具使用不与 local MVP Bearer/Dify App Key 复用的独立凭据。企业 HTTPS 优先；无现成企业入口时，后续任务可使用临时、可撤销、只转发该独立端口的 HTTPS 隧道。
- 原因：Dify 编排需要服务端到服务端的受控业务调用，但不能因 MVP 联调扩大 formal API、PostgreSQL 或浏览器凭据的暴露面，也不能让 synthetic fixture 冒充正式评分。
- 影响：新增 ADR-0007 与 TASK-005A，冻结正式 Dify 资产、离线七工具 OpenAPI、请求限长/限流/超时/日志边界和发布回滚清单。TASK-005A 不访问 Dify、不启动隧道、不实现评分；正式分数仍只允许后续 FastAPI 确定性引擎产生。
- 验证补充（2026-08-13）：quick tunnel 的 stopped 探测保留 timeout/网络不可达成功语义，并只额外接受
  Cloudflare 530、`Server: cloudflare`、独立 `no-store` 与 `text/html` 同时成立的无 origin 元数据组合；401、
  其它响应和不完整 530 继续 fail closed。该证据只证明临时 origin/业务服务撤销，不声称 edge URL 不可达，
  也不读取 response body、URL 或 token。

## DEC-013 首个正式计算仅发布已批准基础档位

- 日期：2026-08-06
- 状态：accepted
- 决定：TASK-005B 只执行受控工作簿 `PreCapture_KEP_04_KEI_10` 的 `AG23` 最大丢帧数基础档位。`AI23` 扣分条款作为已批准来源事实登记，但在两个专用测量变量及完整扣分语义获批前不执行。基础档位必须明确“不含未具备变量的扣分项”，不得命名为完整 KEI、KEP、总分或最终分数。
- 原因：现有历史测量只有通用连续丢帧次数，无法无损映射到连续 33ms 与 100ms 两个变量；大于 4、缺失和非法值也没有批准的插值、外推或保底规则。
- 影响：新增 ADR-0008、受限 DSL、PostgreSQL 规则/测量/Evidence/结果事实、formal capability 与类型化 Web。该决定只授权冻结文件、Sheet、行和单元格的有界纵向切片，不授权其它工作簿公式或完整评分体系。

## DEC-014 正式 Chatflow 使用 Direct Reply answer wrapper 与当前轮次事实绑定

- 日期：2026-08-10
- 状态：accepted
- 决定：企业实测 Chatflow 通过三个互斥 Direct Reply 出口返回统一的 `formal-chat-output.v1` JSON 字符串，`workflow_finished.data.outputs` 必须精确为单一字符串字段 `answer`。Adapter 限长后只解析一次并用严格 Pydantic 契约校验；历史 `outputs.assistant_payload` 仅保留旧回归路径，不是正式事实源。LLM 的 `query-plan.v1` 不包含或回显 `turnRef`；该标识只由 Dify 确定性代码从 FastAPI query envelope 提取并用于工具请求和最终 payload。业务 `publicAnswer` 不作为事实，正式正文和卡片从当前 PostgreSQL snapshot 重建；只有带目标 Dataset 可定位 Citation 的知识回答可使用受控 `publicAnswer`。
- 原因：企业 Streaming API 已确认没有 End 输出节点，`workflow_finished.data.outputs` 只有 Direct Reply 生成的 `answer`；同时把 `turnRef` 或业务数字交给模型生成会破坏当前轮次绑定与唯一确定性评分边界。
- 影响：新增 ADR-0009、TASK-005C、`0005_task005c_dify_turn_binding`、正式 Dify adapter/profile 和可执行 14 节点蓝图。Prompt/HTTP raw template 中系统变量必须使用企业已验证的 `{{#sys.query#}}`、`{{#sys.user_id#}}`；节点 selector 仍使用 `[start-node-id, "sys.query"]`，两种语法不得混用。企业页面编排与发布由主 Review/规划对话执行，仓库实现不得自行修改或发布 Dify。

## DEC-015 企业 GitLab 作为双人 Codex 协作事实源

- 日期：2026-08-10
- 状态：accepted
- 决定：根仓库迁入企业内部 Private GitLab 群组；负责人持有 Maintainer 权限，同事使用 Developer 权限。`main` 只通过 Merge Request 更新并禁止 force push；每个 TASK 使用独立 `codex/*` 分支，实施与 Review 对话分离。
- 原因：当前成果只存在于负责人电脑，无法形成可审查、可恢复、可由同事独立部署的协作闭环。企业 GitLab 满足公司内网、身份与权限管理要求，比个人托管平台更适合当前项目。
- 影响：增加 GitLab CI、CODEOWNERS、MR 模板和 Codex onboarding 手册。真实密钥、受控原文、数据库数据和本机环境继续留在批准的外部系统或各自本机，不随 Git 分发。企业 Runner 未配置时明确登记外部门禁，本地门禁不得因此放宽。

## DEC-016 企业飞书 MVP 的租户内公开范围与通道方案

- 日期：2026-08-11
- 状态：accepted
- 决定：TASK-011A 使用企业自建应用与飞书官方 SDK 长连接接收 `im.message.receive_v1`；同时交付单聊、内部群聊明确 `@机器人`、知识问答与已批准 AG23 基础档位。用户确认公开知识回答和 AG23 基础档位属于同一企业租户内部全员可见信息。
- 权限边界：只响应配置企业 `tenant_key` 下的用户和内部群；外部群、跨租户、机器人消息和未 @ 群消息不执行业务命令。租户内全员可见不授权受限资料正文、密钥、Prompt、模型思维过程、Provider 原始响应、未批准公式、完整 KEI/KEP、最终总分或报告发布。
- 可靠性边界：SDK 负责长连接鉴权和传输加密；事件函数在 3 秒内只完成持久化接收与幂等登记。`event_id` 去重传输投递，`message_id` 和服务端派生 Idempotency-Key 去重业务命令；耗时业务和卡片投影异步执行。
- AG23 边界：飞书通道必须由服务端在 PostgreSQL 中确定性解析并绑定唯一授权运行对象；零个或多个候选进入澄清，用户或模型提供的 UUID 不得直接驱动评分。

## DEC-017 本机测试库使用独立 synthetic S1 principal 支撑飞书公开范围

- 日期：2026-08-12
- 状态：accepted
- 决定：TASK-011A 的固定本机 `imaging_business_test` 通过独立、显式、默认不运行的 TASK-011B CLI，单事务
  create-once/exact-replay 建立一个 synthetic public-S1 tenant/user/role/scope/grant。固定 key 与 stable UUID
  和 local-MVP 分离；提交前复用现有全局唯一 S1 resolver 与共享授权 evaluator 证明唯一有效 principal。
- 原因：真实只读诊断显示测试库当前没有 tenant/user/active S1 scope/valid S1 principal，TASK-011A finalize
  因此正确 fail closed；同租户全员公开 S1 能力已获批准，但不能通过猜 UUID、复用 S2 principal 或把 bootstrap
  隐式塞入 finalize 绕过治理门禁。
- 边界：仅用于固定本机测试库与 leadership demo，不是 production directory 同步；不为每名员工创建内部用户，
  不授权 S2+、受限原文、评分/报告发布或管理操作，不修改 `LocalMvpBootstrapSpec`。CLI 不在应用 startup 运行，
  不接受路径/DSN 参数，也不提供 delete/update；TASK-011A 在真实 bootstrap、finalize 与 E2E 通过前保持未完成。
- 验证补充（2026-08-13）：后续受控 onboarding、provision 与正式 Tool ingress 已从数据库唯一 active
  public-S1 映射成功派生并完成真实 AG23 调用，原 `target-missing` 已不再阻塞 TASK-011A。该事实不改变本
  决策的 synthetic/local-only、S1-only 与非 production directory 边界，也不授权补建 S2 或逐员工目录同步。

## DEC-018 飞书业务卡优先展示授权结果依据

- 日期：2026-08-13
- 状态：accepted
- 决定：飞书结果卡主业务区不显示 UUID，也不以“结果编号”替代。对于已授权 PostgreSQL 结果快照，主区
  使用主体、已批准结果类型与有效轮次数确定性生成自然语言“结果依据”；Dify/LLM 不生成该摘要。完整
  resultRef 与 Trace/Request 保留在低显著性的“技术追踪信息”中，供复制、审计与排障。
- 原因：领导演示应优先呈现业务结论、事实依据与适用边界；长内部 ID 平铺在主区会干扰理解，但删除 ID
  又会破坏结果绑定与可追溯性。
- 边界：无授权结果、无有效轮次、insufficient 或 failed 不得伪造结果依据；本决定不改变 resultRef 的
  PostgreSQL 持久化、当前轮次绑定、幂等、Citation、权限或评分语义，也不授权模型生成业务事实。

## DEC-019 三源并行检索与智能分析回答

- 日期：2026-08-14
- 状态：accepted
- 决定：`TASK-011D` 对每个首次执行的实质知识、分析或正式操作轮次固定并行查询当前用户可见且仍有效的
  PostgreSQL 确定结果、唯一正式 Dify Dataset 与公开网络；外部搜索无条件 attempted，幂等重放复用同一
  turn snapshot，不重复联网。模型只接收服务端净化、预算和绑定的证据 ID，可综合判断但不得创造 Citation、
  URL、resultRef、collectionRef 或正式分数。Web 与飞书从同一 snapshot 投影。
- 原因：既有知识解释器过度依赖固定模板且知识零命中会过早终止，无法对模糊问题提供宏观导览，也不能把
  已有确定结果、正式知识和公开资料放在同一证据面上比较。
- 影响：新增 ADR-0011、TASK-011D、版本化三源/回答/投影契约、只读结果 selector、默认离线外部搜索与
  新 Dify 目标蓝图。`TASK-011B` 继续专指 DEC-017 的 public-S1 bootstrap，不得覆盖或改号；Round 1 不发布
  企业 Dify、不访问真实外网/飞书、不写或重算既有结果，TASK-011A profile 保留为回滚路径。

## DEC-020 TASK-011D Round 2 使用服务端两阶段绑定与单 worker 快照门禁

- 日期：2026-08-14
- 状态：accepted
- 决定：服务端先真并发准备 PostgreSQL/唯一 Dataset/公开网络三源 evidence，只把 locator-free
  `advisor-model-input.v1` 发给 memory-disabled 未发布 Chatflow；Chatflow 仅返回 `advisor-draft.v1`，服务端再按
  本轮准备快照 exact-bind 并重建全部 Citation/URL/resultRef/collectionRef。真实 Provider 使用显式注入的
  provider-neutral HTTPS contract；streaming/blocking 都是单 POST、无模式 fallback/隐式 retry。Round 2 的
  TTL/LRU collection store 为应用级资源，当前正式支持边界固定单进程单 worker；环境/启动参数
  与 PostgreSQL advisory lock 同时执行该门禁，第二 worker 在 Provider 调用前拒绝。
- 原因：完整 evidence 或 locator 进入模型会破坏当前轮证据绑定；gateway 私有内存 store 会让分页跨请求丢失；
  未确认第三方直接检索协议时猜测 vendor payload 会产生无法审计的假联调。
- 边界：默认测试仍完全离线；真实标识/凭据只由受控 profile 注入且不进入仓库/日志/fixture。未发布草稿不发布，
  不修改 Dataset、TASK-011B/TASK-011E 或既有确定分数；关闭 profile 即回滚 TASK-011A。

## DEC-021 飞书富展示使用公开推理轨迹而非隐藏思维链

- 日期：2026-08-14
- 状态：accepted
- 决定：后继独立编号暂定 `TASK-011E`。最终飞书卡默认展示可公开、可核验、可持久化的“分析过程”，明确问题拆解、
  三源支持点、证据比较、事实/推断/假设/建议、备选排除、结论形成、不确定性和下一步验证。简单题先直答，
  复杂题按需用步骤、证据表、权衡矩阵和受控图表，不用一句“综合判断”代替，也不强制固定模板。
- 投影边界：模型只返回版本化、无 locator 的公开 reasoning draft 与当前 evidence ID，不得返回 card JSON、
  `chart_spec`、组件/动作/样式/URL。服务端 exact-bind TASK-011D snapshot 后重建 public trace 和飞书 v2 投影。
  二维数据优先 Markdown 表格；原生 table、bar/line 只有服务端技术 capability 可启用；雷达图保持
  `candidate_disabled`。任何门禁失败按固定链降级，最终 JSON 必须 `<=30KB` 并继续更新同一卡片。
- 安全边界：公开 trace 不是 chain-of-thought 转储。禁止隐藏 system/developer prompt、`agent_thought`、逐 token
  推理、Provider/raw 工具正文和受限资料；每个公开推导步骤必须绑定公开输入、已验证工具/证据或可说明的专业
  判断。canonical trace 在 PostgreSQL 中按 tenant/conversation/owner/scope/turn/snapshot/digest 幂等绑定并在读取时
  重新验权；审计只保存固定事件码、计数和服务端摘要，不保存 draft、消息正文、Provider/raw 工具正文或 wire
  card payload。`TASK-011B` 继续专指 public-S1 bootstrap，不作为本需求 addendum。
- 实施边界：TASK-011D Round 2 代码已在最新增量 `a96b965..a970202` 独立 Review 通过，P0-P3 均为 0；真实
  PostgreSQL EXPLAIN、唯一正式 Dataset、公网 Provider、未发布 Chatflow streaming/formal lifecycle 与幂等重放
  的受控脱敏证据仍是开放门禁，禁止启动 Round 3。TASK-011E 契约在包含该代码与文档清理的完整 HEAD
  `a752d2f0b9d474e5a9fd16432072cd5d9ec00faa` 上冻结；Round 1 只允许独立分支离线契约/投影/Fake，不发布飞书
  或 Dify。外部未发布草稿中的提示规则不构成仓库实现或验收证据。

## DEC-022 受控外部草稿与飞书最小权限准备

- 日期：2026-08-14
- 状态：accepted
- 决定：项目负责人授权 Review/规划角色使用已登录浏览器完成飞书/Dify 官方能力调研和可逆、最小化配置。飞书只
  开通应用身份 `im:message:send_as_bot`、`im:message`、`cardkit:card:write`，不申请用户身份权限；Dify 新建隔离
  Chatflow 未发布草稿，关闭跨轮记忆/隐式重试，写入安全提示并绑定仓库 `advisor-draft.v1`，不修改既有已发布流程。
- 平台门禁：JSON 2.0 富组件目标客户端须 `>=7.20`；共享卡须 `update_multi=true` 且更新窗口为 14 天；服务端不得
  依赖全局 fallback。原生 table 必须根层级、每卡最多 5 个、`page_size=1..10`；Markdown 单组件最多 4 表且单表
  5 行后分页；chart 每卡最多 5 个；`element_id` 以字母开头、唯一且不超过 20 字符；更新不得超过每卡每秒 10 次。
- 边界：权限准备和草稿状态不等于仓库实现、真实消息发送、Provider 联调或生产发布。TASK-011D Round 2 代码 Review
  已通过，但真实 PostgreSQL/Dataset/公网 Provider/Chatflow 受控联调证据仍是开放门禁；TASK-011E 仍须先完成
  Round 1 离线实现和独立 Review。
  不记录或输出凭据、profile、页面/消息正文、Prompt 正文、外部 ID 或知识库内容。

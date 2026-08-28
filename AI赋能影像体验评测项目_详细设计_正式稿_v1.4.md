# AI 赋能影像体验评测项目详细设计（正式稿）

文档版本：v1.5  
文档状态：正式稿（开发实施基线）  
编制日期：2026-07-28；发布日期：2026-07-31；v1.4 修订日期：2026-08-03  
适用周期：2026 年 8 月至 11 月首期建设  
上位文档：《AI 赋能影像体验评测项目概要设计》v1.7  
知识治理基线：`飞书影像体验打分知识底座资料清单与建设建议.md`（2026-07-30）  
当前规则基线：《影像基础体验模型白皮书》2026 年 7 月 V1.1  
首期场景：拍前体验（PreCapture）、拍中体验（Capture）

> 本文档是项目首期开发、测试、部署、验收和移交的正式技术基线，用于指导 Cursor 实施，并由 Codex 负责阶段计划、进度跟踪和质量门禁。凡涉及 KEP/KEI、KKEP/NSM、权重、阈值、准出线和 MP Block 的内容，均以已批准业务规则为准；本文不新增或修改正式评分规则。

本正式稿基于详细设计开发基线 v1.3 整理，并将后端统一确定为 FastAPI/Python 体系。文档已合并实验室结果驱动边界、版本/竞品对比、Jira 证据追溯、确定性公式评分、HTML 报告模板、企业数据库、Document Mind/OpenSearch 外部 API 接入和四个月实施计划。后续影响范围、状态机、数据模型、权限、正式规则或验收口径的变更，必须按照第 19、22 章的变更流程执行。

v1.5 增量修订：按 Dify 平台接入要求，首阶段只维护一个 Dify Dataset，并在该 Dataset 上配置多个职责明确的 Dify Agent。第一周采用人工清洗、人工计算、人工审核、人工发布知识的方式，只交付基础问答 Agent Demo；FastAPI 预留自然语言意图解析、Agent 路由和结构化输出校验接口，后续完整业务工作流继续沿用本正式稿的领域对象和确定性节点。

## 1. 文档控制

### 1.1 目的

本文将概要设计细化为可编码、可测试、可部署和可验收的实现规格，明确：

- 技术栈、仓库布局、组件职责和依赖方向；
- 业务状态机、核心流程、数据库表、文件格式和版本策略；
- Web、业务 API、Worker、Agent Harness、Tool、Skill、MCP 和飞书通道契约；
- 知识发布、权限过滤、证据追溯、人工复核和报告治理的实现方式；
- 本地开发、迁移演练、内网部署、备份恢复和可观测性要求；
- Codex 负责计划与质量门禁、Cursor 负责主要编码的协作机制；
- 四个月任务分解、阶段退出条件和外部依赖门禁。

本文是正式技术基线，不替代业务规则审批、数据字典确认、信息安全审批和项目验收。上述事项通过阶段门禁管理，未满足门禁时不得越级宣称对应能力已经正式可用。

| 文档控制项 | 内容 |
|---|---|
| 文档名称 | AI 赋能影像体验评测项目详细设计 |
| 正式版本 | v1.3 |
| 适用对象 | 项目、产品、测试、开发、质量、知识治理和运维团队 |
| 技术实施 | Cursor 按任务契约实施 |
| 计划与质量 | Codex 维护计划、门禁、Review 和阶段结论 |
| 业务审批 | 规则、数据口径、GO/NO GO、报告发布和验收由对应业务责任角色审批 |
| 数据密级 | 默认 S2；引用 S3 资料时按最严格来源继承 |
| 生效范围 | 首期四个月建设及后续维护，直至新正式版本替代 |

### 1.2 输入与优先级

发生冲突时按以下优先级处理：

1. 已批准且当前生效的业务规则、权限要求和专家结论；
2. 《AI 赋能影像体验评测项目概要设计》v1.7；
3. `飞书影像体验打分知识底座资料清单与建设建议.md`；
4. 本详细设计；
5. ADR、接口文档、任务说明和代码实现；
6. 历史白皮书、汇报材料、讨论稿和模型输出。

若第 1 至 4 层发生冲突，开发任务暂停在对应门禁，不由模型自行裁决。修订上位文档或形成批准记录后再继续。

### 1.3 已冻结项

- 首期只覆盖 PreCapture 和 Capture；PostCapture 进入后续清单。
- 当前规则基线是 V1.1；运行中的 TestRun 固定启动时快照，不自动切换。
- AI 负责发现、举证和解释；系统可以通过确定性评分计算器按已批准规则生成“系统候选分”和“人工复核分”，但大模型不得自由计算或修改分数，未获得正式评分授权前不得标记为正式总分或准出结论。
- 专业实验室负责测试执行、环境控制、采集工具和测量结果质量；AI 助手不执行测试，不把录屏解析作为主能力，只消费实验室结果和可选证据附件。
- 工作流显式编排；生产 Agent 不获得 Bash、浏览器、任意网络、任意文件写入或发布能力。
- 前 3 个月本地开发和迁移，第 4 个月内网单团队试点。
- PostgreSQL 16+ 是事实数据库；知识检索使用 PostgreSQL FTS，pgvector 为可选增强；Redis 只用于队列、缓存和分布式协调，不保存唯一事实；不引入图数据库。
- 公司飞书是业务入口之一；飞书机器人业务通道与受控本地知识导入分离，飞书知识 API 只作为后续可选增强。
- 通用知识检索优先调用公司研测 AI 知识库建设服务；Document Mind/OpenSearch 仅作为特定格式、质量对比和降级 Provider。
- Embedding、Rerank、飞书知识同步、Jira 只读同步、企业身份、文件安全/DLP、视觉理解、备用文档解析和外部可观测平台 API 仅登记为 `candidate_disabled`，未经 ADR、POC、信息安全审批和显式配置不得调用。
- 所有入口调用同一业务服务；不得在 Web、飞书、CLI 或 MCP 中复制业务规则。
- 正式知识、候选知识、用例证据和历史参考分区治理；新导入内容不能自动生效。
- S2/S3 权限在文档、切片、规则原子、缓存、图谱、报告和审计各层继承。

### 1.4 阶段门禁项

以下内容在对应阶段前必须确认，本文只定义承接接口：

| 门禁 | 最晚时间 | 输入 | 未满足时处理 |
|---|---|---|---|
| 实验室结果格式 | 结果接入 POC 前 | 至少一份真实版本结果包和一份竞品样例；字段、KEP/KEI 编码、单位、样本统计、环境、测量方法、既有评分和 Evidence 定位 | 仅使用模拟结果包，不宣称具备正式实验室数据接入能力 |
| 规则原子校对 | 知识 V1 发布前 | PreCapture/Capture 的 KEP、KEI、阈值、权重、公式原文、权威来源定位、机器表达式、计算样例和用例映射 | 规则留在候选区，不进入正式问答和评分 |
| 金标与验收口径 | 正式验收前 | 场景负责人、标注专家、复核人、仲裁人、允许误差、误报/漏报口径 | 只能形成开发验证结果，不能形成正式验收结论 |
| HTML 报告模板批准 | 正式报告发布前 | 已收到原文件；仍需负责人/批准人、字段字典、必填章节、统计排除口径、GO/NO GO 规则、离线依赖和 HTML/PDF 输出确认 | 模板保持 `received_reference`，只生成验证预览或通用开发草稿 |
| 正式知识移交 | 内网部署前 | 导出责任人、受控目录、来源清单、更新周期、权限 scope | 未完成时不得把开发者个人下载目录直接用于试点 |
| 飞书机器人正式身份 | 飞书业务入口上线前 | 正式应用、用户/群组白名单、角色映射、凭据轮换 | Web 可用，飞书机器人入口不得上线 |
| 报告发布配置 | 正式发布前 | 目录、目录负责人、复核/发布角色、可读群组、保留期、外发审批人 | 报告只能保持草稿或开发验证状态 |
| 内网运行条件 | 第 4 个月前 | Linux、容器、模型服务、身份认证、存储、备份责任团队 | 不进入试点，只完成迁移包和演练 |
| 外部 API 生产开通 | M1 知识 POC 前 | Document Mind、OpenSearch、对象存储/RAM、对话模型的账号、Region、Endpoint、配额、密级白名单、数据保留/删除/不训练承诺和 SLA | 只使用 FakeProvider 或脱敏 fixture，不上传真实 S2/S3 文件，不宣称外部 API 已投产 |

### 1.5 关键术语

| 术语 | 含义 |
|---|---|
| KEP | 关键体验路径，定义测试场景和完整操作路径 |
| KEI | 关键体验指标，定义如何测量和判定 |
| KKEP | 从 KEP 中筛选的高频、核心、强感知场景集合 |
| NSM | 北极星准入场景集合，是 KKEP 的进一步子集 |
| 规则原子 | 可执行、可版本化、可追溯的结构化规则记录 |
| Source Artifact | 原始文件或远程文档快照，不等同于正式知识 |
| Evidence Chunk | 从文档或测试材料中切出的可定位证据片段 |
| LabResultPackage | 专业实验室交付的一次结构化评测结果包，包含批次、测量值、统计、结论、既有评分和可选证据附件 |
| MeasurementResult | 从实验室结果包导入并完成 KEP/KEI、单位、环境和来源校验的不可变测量事实 |
| Finding | Agent 组合证据后形成的候选问题结论 |
| ScoreResult | 确定性评分计算器基于固定规则公式、输入指标和证据生成的可复算评分结果 |
| TestRun | 一次指定项目、设备、构建、场景和规则快照的测试批次 |
| WorkflowRun | 围绕一个 TestRun 执行的分析工作流实例 |
| ComparisonStudy | 围绕多个可比 TestRun 建立的版本纵向、竞品横向或混合对比任务 |
| ComparisonRun | 执行对齐、归一化、差值计算、图表生成和结论草拟的对比工作流实例 |
| ComparisonResult | 基于固定输入与规则策略生成的不可变、可追溯对比结果 |
| VisualizationSpec | 由后端生成、前端确定性渲染的声明式图表数据契约 |
| JiraIssue | 从 Jira 导出文件或后续只读 API 标准化的问题单记录 |
| IssueEvidenceLink | JiraIssue 与 Evidence/TestRun 之间带匹配方法、置信度和确认状态的关系 |
| ReportTemplateVersion | 业务报告模板的不可变版本、字段映射和占位符契约 |
| indexVersion | 一次成功知识发布后形成的不可变索引和图谱快照标识 |

### 1.6 设计追溯

| 上位设计域 | 本文承接章节 |
|---|---|
| 建设目标、边界、冻结决策 | 第 1、2、21 章 |
| 总体架构与部署阶段 | 第 3、4、17 章 |
| 知识来源、本地导入、索引和飞书通道隔离 | 第 6、8、14、15 章 |
| 逻辑实体与知识图谱 | 第 6、9 章 |
| Agent、Tool、Skill、MCP | 第 10、11、12 章 |
| 人工复核与报告治理 | 第 5、12、13 章 |
| 四个月实施计划 | 第 19、20 章 |
| 质量指标、迁移、风险 | 第 16、17、18、21 章 |

### 1.7 修订记录

| 版本 | 日期 | 状态 | 说明 |
|---|---|---|---|
| v1.0 | 2026-07-31 | 正式稿 | 基于开发基线 v1.3 定版；冻结实验室结果接入、确定性评分、版本/竞品对比、Jira 追溯、HTML 报告、权限治理、四个月实施计划及 Codex/Cursor 协作规范 |
| v1.1 | 2026-07-31 | 企业化修订 | 将生产事实库升级为 PostgreSQL，加入 Redis Streams 非事实队列、S3 兼容对象存储、租户隔离、PITR/HA/容量扩展；当时登记 FastGPT 工作流/Agent/RAG 的选择性移植设想，该设想已在 v1.4 改为 Python 行为重实现；SQLite 仅保留本地 fixture |
| v1.2 | 2026-07-31 | 外部 API 修订 | 冻结 Document Mind 原生 OpenAPI + OpenSearch 文档切片 API 的解析/切片组合；新增 Provider 状态登记、接口限制、配置、审计、重试、POC 和安全门禁；其余可提升能力登记为默认关闭候选 |
| v1.3 | 2026-07-31 | 模型候选池修订 | 首期对话模型收敛为 GPT-5.6 中转、DeepSeek-V4-Pro、通义千问三选二；Claude、Gemini、豆包保留为后续关闭候选；补充模型资格申请、路由、评测和数据合规门禁 |
| v1.4 | 2026-08-03 | FastAPI 基线修订 | 后端 API、Worker、Scheduler、Agent Runtime 和知识工程统一迁移到 Python 3.12、FastAPI、Pydantic v2；前端继续使用 React/TypeScript，并通过 FastAPI OpenAPI 生成客户端；补充 Python 知识工程迁移、uv/Alembic/pytest、持久任务边界及 ASGI 部署规范 |

## 2. 现状评估与演进策略

### 2.1 可复用现状

工作区已有 `knowledge_research` TypeScript pnpm 工程，当前包含：

- TypeScript `@knowledge/core`：本地、飞书和远程数据源，Markdown/TXT/PDF 解析，文档/章节/证据块构建，当前以 SQLite/FTS5/sqlite-vec 为本地工程实现；仅作为迁移期间的行为参考；
- TypeScript `@knowledge/cli`：`build/search/explain/status`，迁移后由 `knowledge_cli` Python 命令替代；
- TypeScript `@knowledge/mcp`：`knowledge_build/search/explain/status`，迁移后由 `knowledge_mcp` Python 适配替代；
- TypeScript `@knowledge/skill`：query rewrite、检索规划提示和多轮探索建议，迁移后由 `knowledge_skills` 管理；
- 临时库构建后原子替换、构建日志、检索 trace 和回归测试基础。

详细设计不直接把该 TypeScript 工程作为生产运行时，而是先冻结其 JSON 契约、fixture、检索回归和行为，再迁移为 Python 包。迁移期间 TypeScript 工程仅作为只读参考和对照实现；Python 实现通过同一金标测试后，Node 版本退出生产运行时。

### 2.2 首批改造差距

| 现状 | 目标 | 处理方式 |
|---|---|---|
| 数据库位置固定为工作区 `.knowledge/db.sqlite` | 企业版 PostgreSQL、Redis 和 S3 兼容存储配置化 | 增加 `StorageConfig`，保留本地 fixture 适配器并提供迁移命令 |
| `ContentType` 仅含 Markdown/Text/PDF | 接入飞书导出的 DOCX、XLSX、CSV、PPT/PDF 和实验室结果包 | 保持通用解析器边界，新增本地导出 manifest 和格式 adapter |
| 文档表缺少版本、状态、密级和权限范围 | 所有检索对象继承来源权限和发布状态 | 通过业务库扩展表关联，不直接破坏 V1 检索表 |
| 已有飞书源以 App ID/Secret 拉取 | 首期不依赖个人授权或飞书 API | 保留现有适配器但默认关闭；优先建设受控本地导入，后续需要时再评估应用身份同步 |
| 全量构建面向单个源 | 多批次本地导入、候选发布、上一版回退 | 增加 Source Registry、IngestRun、Release Candidate 和快照切换 |
| MCP 可直接 build | 生产分析 Agent 只能读，管理员才可 build/publish | MCP 按调用方注册只读集和管理集，API 统一鉴权 |
| 只有知识域，无业务工作流 | 支持 TestRun、AgentRun、Review、Report、Feishu Channel | 在同一 monorepo 增加独立应用与领域包 |
| 无正式迁移机制 | 第 3 个月在干净环境重建并恢复 | migration、export/import、backup/restore、reindex 脚本纳入交付 |

### 2.3 演进原则

1. 保持 `knowledge_core` 独立，不让它依赖 Web、Agent、飞书机器人或影像业务状态机。
2. 领域数据通过 Python `imaging_domain` 包组织，知识查询通过适配器调用 `knowledge_core`。
3. 业务事实库与知识检索库使用同一 PostgreSQL 集群的独立数据库/Schema，避免知识构建影响业务事务；二者通过稳定 ID 和 `indexVersion` 关联。SQLite 仅保留为本地测试和离线 fixture 适配器，不进入生产事实链。
4. `knowledge_core` 的破坏性接口变更必须提供兼容层和迁移说明；迁移期间可由 TypeScript 参考实现提供行为对照。
5. 本地导出文件先复制为不可变受控快照，再解析和发布；在线查询不得实时直连飞书。可选远程源同样先落 Source Artifact。

### 2.4 非设计范围

- 不重新定义或调整 KEP/KEI、KKEP/NSM、权重、阈值、准出线和 MP Block；
- 不实现 UTP 自动执行、真机池、性能采集底座和全量 440 条用例；
- 不覆盖 PostCapture 和复杂主观人因边界；
- 不建设多租户、复杂组织权限平台、分布式检索或独立图数据库；
- 不让 AI 自动批准知识、正式关系、复核结论或报告；
- 不为 Web、飞书、MCP 和 CLI 分别实现业务逻辑；
- 不在生产环境同时维护 SQLite 和 PostgreSQL 双写；迁移期间使用一次性导出、校验和切换窗口。

## 3. 技术基线

### 3.1 技术栈

| 类别 | 选型 | 用途与约束 |
|---|---|---|
| 运行时 | Python 3.12、FastAPI、Uvicorn、Pydantic v2 | API、Worker、Agent Runtime 和知识工程统一 Python 运行时；Python 版本通过 `.python-version`/容器镜像锁定 |
| 包管理 | `uv`、`pyproject.toml`、`uv.lock` | 后端依赖和命令统一由 uv 管理；前端仍单独使用 pnpm |
| Web | React 19、Vite、React Router、TanStack Query、Ant Design | 业务台界面；组件版本锁定；不将权限判断只放在前端 |
| 图谱 | Cytoscape.js | 按需展开、布局、筛选和路径高亮；禁止一次加载全库 |
| API | FastAPI、Pydantic v2、OpenAPI 3.1、StreamingResponse/SSE | Pydantic 模型是请求、响应和事件 Schema 的代码事实源；统一校验、错误模型、OpenAPI 和客户端生成 |
| 数据访问 | SQLAlchemy 2、psycopg 3、Alembic | PostgreSQL 事务、外键、JSONB、行级锁和异步连接池；复杂查询允许使用 SQLAlchemy Core，不引入第二套 ORM |
| 知识检索 | PostgreSQL FTS（`tsvector`/GIN）+ 可选 pgvector；平台检索适配器 | 结构化过滤优先，FTS 必须可运行，向量不可用时降级；借鉴 FastGPT 的 Query Extension/混合召回/Rerank，但由本项目契约和权限层包裹 |
| 规则计算 | 受限公式 DSL + Python `Decimal` | 执行分段、扣分、权重、封顶和舍入；禁止 `eval`、动态 Python 或让模型计算 |
| Worker | 独立 Python 进程 + PostgreSQL 任务事实表 + Redis Streams | PostgreSQL 保存任务状态和 outbox；Redis 只负责唤醒、消费组、租约辅助和短期协调，任务必须可从 PostgreSQL 重放 |
| 文档解析与分块 | `ParserGateway` + Document Mind；`ChunkingGateway` + OpenSearch 文档切片 API；领域结构化适配器 | 通用文档先解析为统一 DocumentModel/Markdown，再生成候选语义 Chunk；XLSX/CSV 实验室结果、规则原子和 Jira 映射仍按领域 Schema 确定性导入 |
| Agent | 独立 Python Agent Runtime + 企业批准模型 API | 参考 FastGPT Agent Loop/Tool Provider 行为并在 Python 中重实现；显式工具白名单、结构化输出、预算和可中止 |
| Workflow | 独立 Python Workflow Runtime | 参考 FastGPT workflow dispatch 的节点/边/子流程/事件行为并在 Python 中重实现；业务状态机和高权限动作仍由本项目控制 |
| 测试 | pytest、pytest-asyncio、httpx/ASGITransport、Playwright | 单元/契约/集成/E2E 分层；真实飞书和模型测试隔离 |
| 质量 | Ruff、mypy 或 Pyright、pip-audit、dependency/license audit | CI 门禁；新增依赖需 ADR 或任务说明 |
| 对象存储 | S3 兼容接口（公司对象存储/MinIO/OSS）+ `boto3` 或公司 Python SDK | 原始导出、上传、证据附件和报告统一保存逻辑 URI；不把大文件写入 PostgreSQL |
| 部署 | 本地 profile；内网 Docker Compose/Kubernetes 或公司等价方式 | Web/API/Worker/Scheduler 分进程，PostgreSQL、Redis、对象存储独立持久化 |

技术版本在后端 `pyproject.toml`、`uv.lock`、`.python-version` 和 `docs/adr/ADR-0001-tech-baseline.md` 中固化，前端依赖在 `apps/web/package.json`/`pnpm-lock.yaml` 中固化。实现开始时先验证 FastAPI、SQLAlchemy/psycopg、redis-py、对象存储 SDK 和 pgvector migration 的兼容性；本地 SQLite 仅用于 fixture，不得形成第二套生产数据访问路径。

### 3.1.1 外部 API 状态登记

| 能力 | 状态 | 当前决定 | 启用约束 |
|---|---|---|---|
| 通用知识检索 | `required_pending_approval` | 公司研测 AI 知识库建设服务，适配器 `CompanyKnowledgeGateway` | 统一查询 API、Agent/空间、证据定位、权限和数据策略确认后启用 |
| 特定格式解析 | `candidate_pending_approval` | 阿里云 Document Mind，适配器 `DocMindParserAdapter` | 仅特定格式/质量对比/降级，不能直接发布知识 |
| 特定语义切片 | `candidate_pending_approval` | 阿里云 OpenSearch 文档切片 API，适配器 `OpenSearchChunkingAdapter` | 仅特定格式/质量对比/降级，不能直接发布知识 |
| 对话回答大模型（首期） | `required_pending_approval` | 公司 TranAI OpenAI 兼容接口，适配器 `TranAIModelAdapter` | 只由 FastAPI 服务端注入 Key 和员工身份 Header；实际模型 ID 以平台确认为准 |
| 对话回答大模型（后续） | `candidate_disabled` | Claude、Gemini、豆包等保留为后续候选 | 首期不申请、不配置凭据、不调用 |
| Embedding API | `candidate_disabled` | 预留 `EmbeddingGateway`，首期允许仅使用 FTS | 不安装 Provider SDK、不配置密钥、不发起调用 |
| Rerank API | `candidate_disabled` | 预留 `RerankGateway` 和检索 trace 字段 | 金标证明收益并完成 ADR 后启用 |
| 飞书知识/Jira 只读同步 API | `candidate_disabled` | 保留 `SourceSyncGateway` 设计；首期仍走受控导出 | 不实时直连作为事实；未来仍须落 Source Artifact |
| 企业身份、文件安全/DLP API | `candidate_disabled` | 预留 `IdentityProvider`、`SecurityScanGateway` | 公司平台和信息安全批准后启用，不把受限文件发往公共扫描服务 |
| 视觉理解、备用解析、翻译 API | `candidate_disabled` | 只可补候选 Evidence 或作为主解析降级 | 不生成 MeasurementResult、RuleAtom 或 ScoreResult |
| 外部可观测平台 API | `candidate_disabled` | 保留 OpenTelemetry Exporter 接口 | 首期接公司日志系统；不得导出原文、密钥和模型思维过程 |

`candidate_disabled` 是强制运行状态：默认功能开关为 `false`，启动配置 Schema 拒绝为其加载凭据，构建产物不得因为候选登记自动引入对应 SDK。候选能力转为启用必须新增 ADR，记录 Provider、Region、密级、保留/删除/训练政策、SLA、配额、POC 指标、回滚方式和批准人。

### 3.2 目标仓库结构

```text
repo/
  apps/
    web/                 # React 业务台
      package.json       # 仅前端 pnpm 工程
    api/                 # FastAPI 业务 API、OpenAPI、依赖注入
    worker/              # Python 持久任务、解析、Agent 工作流
    scheduler/           # Python 导入目录检查、来源陈旧提醒、完整性检查、清理任务
    feishu_channel/      # WebSocket/Webhook 协议适配
  src/
    platform_workflow/   # 独立节点/边/运行时 Python 包
    platform_agent/      # Agent Loop、Tool Provider、预算、取消和输出校验
    platform_retrieval/  # Query Extension、混合召回、Rerank 和检索 trace 适配
    platform_events/     # SSE、运行事件、trace 和响应持久化适配
    knowledge_core/      # 迁移后的 Python 知识核心
    knowledge_cli/       # Python CLI
    knowledge_mcp/       # Python MCP 适配
    knowledge_skills/    # Python Skill 定义与加载器
    imaging_domain/      # 实体、枚举、状态机和领域错误
    contracts/           # Pydantic API/Event/Agent/Tool 模型与 OpenAPI
    database/            # SQLAlchemy 连接、Alembic migration、repository
    storage/             # Local/Shared/Object Storage 接口
    provider_adapters/   # DocMind/OpenSearch/Model Provider Adapter；候选只保留接口
    workflow/            # 显式工作流编排与节点定义
    agent_runtime/       # ModelGateway/Runner/Registry/Validator
    imaging_tools/       # 实验室工作簿解析、字段映射、评分和对比工具
    feishu_adapter/      # 飞书 API 客户端、身份、资源下载
    report/              # 报告事实模型与渲染
    observability/       # 日志、指标、审计、request context
  tests/
    fixtures/            # 脱敏模拟材料和契约样例
  skills/                # 领域 Skill 版本化定义，只含受控说明与 schema
  workflows/             # 工作流 YAML/JSON 定义及版本
  docs/
    adr/
    api/
    data_dictionary/
    plans/
    tasks/
    runbooks/
    third_party/         # 第三方源码版本、文件范围、许可证和移植记录
  migrations/            # Alembic 版本化迁移
  scripts/
  data/                  # 默认本地数据根目录，真实内容 gitignore
  .env.example
  docker-compose.yml
  pyproject.toml
  uv.lock
  .python-version
  pnpm-lock.yaml         # 仅锁定前端依赖
```

### 3.2.1 FastGPT 参考与 Python 重实现边界

本项目不把 FastGPT 作为生产外部服务依赖，也不直接部署其控制台作为用户界面。Cursor 可以参考 FastGPT 主干中的工作流、Agent Loop、Query Extension、混合召回和 Rerank 行为，但必须在 Python 中按本项目 contracts、权限、数据模型和可观测性约束重新实现。不得把 TypeScript 运行时直接作为生产依赖。

| FastGPT 参考模块 | 本项目落点 | Python 重实现的参考行为 | 明确不采用 |
|---|---|---|---|
| `packages/service/core/workflow/dispatch` | `platform_workflow` | 节点/边调度、子流程、循环/并行、取消、运行期摘要 | FastGPT 应用状态、计费和商业节点 |
| `packages/service/core/dataset/search` | `platform_retrieval` | Query Extension、混合召回、Rerank、去重、检索 trace | Dataset/Team 数据模型和默认权限语义 |
| `packages/service/core/workflow/dispatch/ai/agent` | `platform_agent` | Agent Loop、Tool Provider、预算、输出校验、子流程响应 | 任意高权限工具、产品内置提示词和业务规则 |
| 运行事件/SSE/节点响应 | `platform_events` | 事件序列、流式输出、持久化摘要、OpenTelemetry 适配 | FastGPT 前端协议和用户界面 |

Python 重实现层必须提供本项目自己的接口，不允许业务代码直接依赖 FastGPT 文件路径、MongoDB Schema、FastGPT API URL 或 FastGPT 服务进程。每个参考模块在 `docs/third_party/fastgpt_source_map.yaml` 登记源 commit、文件范围、许可证、行为差异、变更摘要和测试覆盖。

现有 `knowledge_research` 在第 1 个开发任务中处理：冻结 JSON 契约、fixture、检索回归和行为基线，随后将核心能力迁移到 `knowledge_core`、`knowledge_cli`、`knowledge_mcp`、`knowledge_skills` Python 包。迁移期间保留 TypeScript 工程作为只读对照，不加入生产镜像；不得长期保留嵌套 Git 仓库。迁移前保留其 Git 历史或形成一次带来源说明的合并提交。

### 3.3 依赖方向

```text
apps/web -> contracts
apps/api -> contracts + imaging_domain + database + storage + workflow + platform_events
apps/worker -> workflow + platform_workflow + platform_agent + platform_events + imaging_tools + provider_adapters + knowledge_core
apps/scheduler -> storage + knowledge_core + database；启用可选飞书同步时再依赖 feishu_adapter
apps/feishu_channel -> feishu_adapter + contracts + API client

workflow -> imaging_domain + contracts + platform_workflow + agent_runtime + repositories
agent_runtime -> contracts + platform_agent + imaging_domain + observability
platform_workflow -> contracts + platform_events
platform_agent -> contracts + platform_events + observability
platform_retrieval -> contracts + storage + observability
platform_events -> contracts + observability
imaging_tools -> contracts + storage + observability
provider_adapters -> contracts + storage + observability
knowledge_mcp + knowledge_cli -> knowledge_core
knowledge_core -> parser/storage/retrieval only
```

`domain` 和 `contracts` 不依赖具体框架。Web 不直接访问 PostgreSQL、Redis、对象存储或本地文件；飞书通道不直接访问业务 repository；Agent Runtime 不依赖报告发布和知识审批实现。

### 3.4 进程与端口

| 进程 | 默认开发端口/方式 | 职责 |
|---|---|---|
| web | `127.0.0.1:5173` | 页面与静态资源，代理到 API |
| api | `127.0.0.1:8000` | FastAPI 同步业务 API、SSE 事件流、鉴权和状态机命令 |
| worker | 无监听端口 | 领取持久任务，运行工具和 Agent |
| scheduler | 无监听端口 | 导入目录检查、来源陈旧提醒、完整性检查、清理和备份触发 |
| feishu_channel | WebSocket 出站；Webhook 模式按配置监听 | 协议接入、去重、路由和卡片更新 |
| `knowledge_mcp` | stdio | Codex/调试/受控 Agent 工具入口 |

所有端口和进程开关可配置。开发默认只监听回环地址；内网部署通过反向代理提供单一入口。

## 4. 总体组件设计

### 4.1 运行架构

```text
Web / Feishu / CLI / MCP
          |
          v
     Business API ---------> AuthZ / Audit / OpenAPI
          |
          +----> Business DB (PostgreSQL)
          |
          +----> Persistent Job Queue ----> Worker
                                           |  |
                                           |  +--> Agent Harness --> Approved Model API
                                           +-----> Deterministic Imaging Tools
                                           +-----> Knowledge Service
                                                       |  +--> ParserGateway --> Document Mind OpenAPI
                                                       |  +--> ChunkingGateway --> OpenSearch Split API
                                                       |
                                    Knowledge DB + PostgreSQL FTS + optional pgvector
                                                       |
                                    Source Snapshots / Published Index

Scheduler --> local import integrity / stale-source reminder / cleanup / backup
ObjectStorage interface --> local controlled directories / internal storage
```

### 4.2 组件职责

#### Web

- 提供实验室结果导入、进度、数据质量、证据与问题、规则评分、对比、图谱、复核、报告和管理页面；
- 只消费 API 返回的已授权视图；
- 通过 SSE 接收工作流事件，通过查询接口补偿断线期间状态；
- 对演示数据、候选结论、已复核结论和正式发布结果提供显式视觉区分。

#### Business API

- 验证身份、角色、scope、输入 Schema 和幂等键；
- 执行 TestRun、WorkflowRun、Review、Report、Knowledge Release 状态机命令；
- 生成短事务数据库写入和 outbox 事件，不在请求线程执行长任务；
- FastAPI `BackgroundTasks` 只允许执行可丢失、可重复的请求后辅助动作，不得承载解析、切片、Agent、评分、报告、发布或任何需要恢复的业务任务；
- 返回统一错误对象和 `requestId`；
- 为 Web、飞书、MCP 管理工具提供同一业务能力。

#### Worker

- 通过租约领取队列任务；
- 持久任务以 PostgreSQL `jobs`/outbox 为事实源，以 Redis Streams 负责唤醒和消费协调；Redis 丢失后必须可由 PostgreSQL 重放；
- 执行工作簿探测、页签分型、字段映射、测量值归一化、质量校验、确定性评分、Agent 节点和报告渲染；
- 定期更新心跳和进度，尊重取消标记；
- 每个节点按幂等键写入结果，重启后从最后成功节点恢复；
- 不执行审批、外发、权限配置等高权限动作。

#### Scheduler

- 定时检查受控导入目录是否出现带完整来源清单的新导出批次，并只创建候选导入任务；
- 根据来源台账和复核周期生成陈旧资料提醒，不宣称自动感知飞书原文变化；
- 每日执行全量完整性校验、过期上传清理和备份检查；
- 只创建持久任务，不直接跑长逻辑；
- 同一调度项通过数据库锁保证单实例执行。

#### Platform Runtime（Python）

- 在 Python 中按已登记的公开行为参考重新实现工作流、Agent 和检索通用运行时；
- 通过本项目的 Pydantic `contracts`、`ToolRegistry`、`EventSink` 和权限上下文对外提供能力；
- 运行时不调用 FastGPT 服务、不读取 FastGPT 数据库，不暴露 FastGPT API 或前端；
- 任何平台层结果都必须回到本项目的业务 Repository、Evidence 和审计链；
- 平台层可以独立升级或被替换，不能成为 KEP/KEI、评分或发布规则的事实源。

#### Knowledge Service

- 包装迁移后的 `knowledge_core` 和 `platform_retrieval`；
- 先做权限、发布区、适用范围和生效时间过滤，再执行结构/FTS/向量检索；
- 对规则查询优先读取规则原子，对解释查询补充原文证据；
- 返回 `indexVersion`、检索计划、trace、来源和降级状态；
- 索引构建失败继续服务上一版。

#### External Provider Gateways

- `ParserGateway` 的首期主实现为 `DocMindParserAdapter`，只接受已登记 Source Artifact，异步提交解析任务并把原始响应、标准化 DocumentModel、Markdown 和来源定位保存到受控对象存储；
- `ChunkingGateway` 的首期主实现为 `OpenSearchChunkingAdapter`，只接受已标准化的 text/Markdown/HTML，返回候选 `chunks/nodes/rich_texts/sentences`；
- Provider Adapter 不得直接访问业务状态机、批准知识、写当前索引、创建 RuleAtom/MeasurementResult/ScoreResult 或发布报告；
- 所有外部请求由 Worker 执行，使用持久任务、幂等键、Credential Provider、密级路由、超时/重试/熔断、请求/响应哈希和审计；
- 对话模型仍通过 `ModelGateway` 访问。候选 API 只有接口和 Feature Flag，不进入生产依赖图。

#### Agent Harness

- 以 `platform_agent` 为通用循环实现，以本项目 `AgentRunner`、Tool 白名单和权限策略为最终控制层；
- 固定模型、Agent、Skill、Tool 和工作流快照；
- 执行模型请求、工具调用、结果回填、输出校验循环；
- 控制步骤、Token、时长、输出大小、重试和取消；
- 保存事件、摘要、原始响应受控引用和成本；
- 不承载 KEP/KEI 业务规则。

#### Feishu Channel

- 将消息、文件和卡片回调转换为 API 命令；
- 负责消息去重、会话隔离、资源下载前校验和响应卡片；
- 不根据卡片按钮自行更改数据库；
- 无权或权限不明时返回最小提示，不泄露节点名称或统计。

### 4.3 一致性边界

首期不做分布式事务，采用“数据库事务 + outbox + 幂等消费者”：

1. API 在一个事务中写业务状态和 `outbox_events`；
2. Worker/Scheduler 轮询并领取事件或任务；
3. 外部副作用使用稳定 `idempotency_key`；
4. 成功后记录外部引用；失败按分类重试；
5. 达到重试上限进入人工处理队列，不回滚已完成的前置事实。

知识索引是可重建投影，不是唯一事实源。业务库保存来源、版本、审批和关系；成功构建后以 `indexVersion` 原子切换当前投影。

## 5. 业务流程与状态机

### 5.1 状态机通用规则

- 状态只能通过领域命令迁移，禁止 controller、Worker 或 SQL 脚本直接写状态字段。
- 每次迁移校验“当前状态 + 命令 + 操作者角色 + 资源 scope + version”；使用乐观锁 `row_version` 防止乱序覆盖。
- 每次成功迁移追加 `state_transitions` 和 `audit_events`，记录原因、操作者、来源通道、前后状态和关联对象。
- 重复命令携带相同 `idempotencyKey` 时返回首次结果，不产生第二次迁移或外部副作用。
- 终态对象原则上不可修改；修订通过创建新版本或新运行完成。
- 所有 UTC 时间使用 ISO 8601 存储，展示时按用户时区转换；业务批次额外保存测试时区。

### 5.2 知识接入与发布

#### 5.2.1 主流程

```text
registered
  -> fetching
  -> fetched
  -> parsing
  -> parsed
  -> awaiting_review
  -> approved
  -> building
  -> published

任一处理阶段 -> failed -> retrying -> 原处理阶段
awaiting_review -> returned | rejected | test_run_only
published -> superseded | revoked
```

#### 5.2.2 状态定义

| 状态 | 含义 | 允许动作 |
|---|---|---|
| `registered` | 来源已登记，尚未获取内容 | fetch、cancel |
| `fetching` | 将导出文件复制到受控快照区；可选远程源启用时负责获取内容 | heartbeat、fail、complete |
| `fetched` | 原始快照、哈希和权限已固化 | parse、quarantine |
| `parsing` | 正在生成文档、章节、证据块和候选关系 | heartbeat、fail、complete |
| `parsed` | 解析成功，已生成差异摘要 | submit_review |
| `awaiting_review` | 等待有权限审批人处理 | approve、return、reject、test_run_only |
| `approved` | 已批准进入候选发布批次 | build |
| `building` | 正在构建候选索引和图谱 | heartbeat、fail、publish |
| `published` | 已成为指定 `indexVersion` 的有效知识 | supersede、revoke |
| `returned` | 需补充版本、来源、范围或字段 | edit、resubmit、reject |
| `rejected` | 不允许进入正式知识 | archive |
| `test_run_only` | 仅绑定 TestRun，不进入普通问答 | attach、expire |
| `superseded` | 已被新版本替代，仅历史检索可见 | history_read |
| `revoked` | 源删除、撤权或发布错误后撤销 | audit_read |
| `failed` | 技术失败且原因已记录 | retry、abort |

#### 5.2.3 发布原子性

一次知识发布创建 `knowledge_release`：

1. 固定输入文档版本、规则原子、关系和权限快照；
2. 在独立临时 PostgreSQL Schema/Database 构建候选索引、manifest 和图谱投影；
3. 运行 Schema、引用、权限、规则冲突、FTS、可选 pgvector 和金标检索检查；
4. 全部硬门禁通过后生成新 `indexVersion`；
5. 在短事务中切换 `current_knowledge_release_id`；
6. 保留上一版用于快速回退；
7. 异步清理更老投影，但审计、来源快照和批准记录按保留策略保存。

解析部分失败时允许生成 `degraded` 候选，但不得自动发布。审批人必须看到失败清单；正式规则区存在解析失败或孤立引用时，发布硬失败。

### 5.3 TestRun 与实验室结果包

```text
draft -> validating -> ready -> running -> completed
                  \-> invalid
running -> cancelling -> cancelled
running -> failed -> retrying -> running
completed -> archived
```

| 状态 | 进入条件 | 退出条件 |
|---|---|---|
| `draft` | 已创建批次，可补充元数据和文件 | 用户提交校验 |
| `validating` | manifest、文件、哈希、MIME、权限和场景校验中 | 通过到 `ready`，失败到 `invalid` |
| `invalid` | 存在缺失、冲突、不支持或安全问题 | 修正后重新校验；不可直接运行 |
| `ready` | 元数据完整，规则和工具快照可解析 | 创建 WorkflowRun |
| `running` | 至少一个有效 WorkflowRun 正在执行 | 所有强制节点完成、失败或取消 |
| `completed` | 工作流完成并产生可查看结果 | 归档或发起新的分析版本 |
| `cancelling` | 已请求取消，等待运行节点安全停止 | Worker 确认后到 `cancelled` |
| `failed` | 基础设施或不可恢复输入错误 | 有条件重试或创建修订 TestRun |

TestRun 在进入 `ready` 时冻结：项目、产品、机型、设备、软件版本、构建号、场景、实验室结果包、规则版本、知识索引版本、时区、文件哈希集合和数据密级。修改冻结字段必须创建新 revision，不在原记录上覆盖。

`LabResultPackage` 是 TestRun 的主要输入，允许一个工作簿同时包含用例定义、测量结果、竞品结果和历史页签，但必须先完成页签角色识别与人工确认。页签状态为 `deprecated` 或 `ignored` 的数据不得进入当前评分与对比；工作簿批注只能生成治理候选，不得自动修改 RuleAtom。

### 5.4 WorkflowRun

#### 5.4.1 状态

```text
queued -> running -> awaiting_review -> completed
             |             |
             |             +-> cancelled
             +-> insufficient_data -> completed
             +-> failed -> retrying -> running
             +-> cancelling -> cancelled
```

`completed` 表示工作流按其定义结束，不等于报告已批准或结论为正式结论。

#### 5.4.2 固定节点

| 顺序 | 节点 | 类型 | 必要输入 | 成功输出 |
|---:|---|---|---|---|
| 10 | `validate_lab_package` | 确定性 | TestRun、结果包、manifest | 文件安全、哈希、格式与批次校验结果 |
| 20 | `profile_workbook` | 确定性 Tool | XLSX/CSV/报告文件 | 工作簿结构、页签、表头、公式和批注画像 |
| 30 | `resolve_sheet_roles` | 确定性 + 人工门禁 | 页签画像、映射配置 | 页签角色/状态及阻断清单 |
| 40 | `parse_lab_results` | 确定性 Tool | 有效页签、字段映射版本 | MeasurementResult、样本和来源单元格 |
| 50 | `map_case_kep_kei` | 确定性 Tool | TCID、KEP/KEI 编码、用例库 | 用例/指标映射结果和未匹配项 |
| 60 | `normalize_measurements` | 确定性 Tool | 测量值、单位、环境、样本 | 保留原值的标准化测量结果 |
| 70 | `validate_data_quality` | 确定性 | MeasurementResult、用例和比较口径 | 质量检查、阻断项和可比性标记 |
| 80 | `resolve_rule_formula` | 确定性 | 规则快照、指标范围 | 唯一 RuleAtom、公式及原文定位 |
| 90 | `calculate_candidate_score` | 确定性 | 已校验测量值、RuleAtom、公式 | 候选 ScoreResult、公式代入和逐项明细 |
| 100 | `analyze_history_and_jira` | Agent + 校验 | 测量结果、评分、Jira/历史问题 | 候选 Finding 和问题证据关系 |
| 110 | `draft_report` | Agent + deterministic renderer | 已校验事实、候选分和 Jira | 含公式应用过程的报告 JSON 草稿 |
| 120 | `human_review` | 人工节点 | 原始单元格、质量检查、Finding、候选分 | Review 决策和必要修正 |
| 130 | `finalize_reviewed_score` | 确定性 | 已接受/修正的测量值与同一公式 | 复核 ScoreResult 或不可计算原因 |
| 140 | `finalize_draft` | 确定性 | 草稿、复核结果、复核分 | 待批准报告版本 |

若页签角色不确定、TCID/KEP/KEI 无法唯一映射、单位不兼容、样本数不足、环境不匹配或来源单元格丢失，相应记录转为 `blocked/insufficient_data`，不得由 Agent 猜测补齐。可选日志、截图和录屏只补充证据定位，不参与首期主测量值生成。

评分节点必须先取得唯一、当前有效且适用的 RuleAtom，并校验公式能够定位到权威来源文档。公式缺失、来源定位缺失、变量不全、单位不兼容、规则冲突或计算器不支持该公式版本时，不得给出数值分数，返回 `score_unavailable` 及具体原因。人工修正输入后不得覆盖候选分，必须生成新的复核 ScoreResult 并通过 `supersedes_id` 建立关系。

#### 5.4.3 节点执行状态

每个 `workflow_node_run` 使用 `pending/runnable/running/succeeded/failed/skipped/cancelled/waiting_human`。节点成功结果不可变；重试创建新的 `attempt_no`，并通过 `(workflow_run_id, node_key, attempt_no)` 唯一约束。

节点是否可运行由工作流引擎根据前置节点和条件表达式判断。条件表达式只能访问结构化输出白名单字段，不执行任意脚本。

#### 5.4.4 ComparisonStudy 与 ComparisonRun

WorkflowRun 继续只处理一个 TestRun，不扩展为多主体语义。跨版本和跨产品分析由 ComparisonStudy 聚合已经完成或达到允许复核状态的 TestRun，并由独立 ComparisonRun 执行：

```text
draft -> validating -> ready -> running -> awaiting_review -> completed
                  \-> incomparable -> completed
running -> failed -> retrying -> running
running -> cancelling -> cancelled
```

`ComparisonStudy.study_type`：`vertical_version/horizontal_competitor/mixed`。每个 Study 至少包含一个 `baseline` 和一个 `candidate/competitor`，冻结主体、TestRun 集合、场景、用例/指标范围、规则策略、统计策略、知识版本和权限范围。修改冻结字段必须创建 revision。

ComparisonRun 固定节点：

| 顺序 | 节点 | 类型 | 输出 |
|---:|---|---|---|
| 10 | `resolve_subjects` | 确定性 | 产品、版本、竞品和 TestRun 绑定 |
| 20 | `validate_comparability` | 确定性 | 字段级可比性矩阵和阻断项 |
| 30 | `align_metrics` | 确定性 | 按场景、用例、指标、单位和采集方法对齐的数据集 |
| 40 | `normalize_rule_version` | 确定性 | 原始分、归一化分或不可归一化原因 |
| 50 | `calculate_comparison` | 确定性 | 差值、变化率、排名、样本统计和限制 |
| 60 | `link_issues_evidence` | Agent + 校验 | Jira/历史问题候选关联 |
| 70 | `draft_comparison_insight` | Agent | 只基于 ComparisonResult 的变化摘要和原因候选 |
| 80 | `build_visualizations` | 确定性 | VisualizationSpec 和精确值表 |
| 90 | `human_review` | 人工节点 | 可比性、候选原因和问题关联确认 |
| 100 | `finalize_comparison` | 确定性 | 不可变 ComparisonResult 集合 |
| 110 | `draft_report` | Agent + deterministic renderer | 按选定模板契约生成报告草稿 |

可比性硬校验至少包括：场景、测试用例/体验路径、指标定义、单位、采集工具和版本、环境分桶、测试步骤、样本方法、规则版本和原始数据可用性。硬字段不一致的指标不得进入数值排名；允许转换的单位必须使用白名单换算并保留原值。

不同 TestRun 使用不同规则版本时，同时保留 `original_score` 和可选 `normalized_score`。只有原始指标、公式变量和 Evidence 完整时，才允许用 ComparisonStudy 冻结的经批准规则版本重新计算 normalized score；否则 `normalization_status=unavailable`，回答和报告不得把原始总分差异解释为产品变化。

### 5.5 Finding 与人工复核

Finding 生命周期：

```text
candidate -> review_required -> accepted
                             -> corrected
                             -> rejected
                             -> insufficient_data
accepted/corrected -> included_in_report
```

强制复核条件：

- `confidence < 0.8`；
- `riskLevel = high`；
- 规则引用为空、版本不当前或适用范围存在歧义；
- 原始工作簿单元格/报告页/附件定位、哈希或来源权限校验失败；
- 同一范围存在多条当前规则冲突；
- 模型建议责任域、相似关系或规则优化候选需要发布为正式关系；
- 抽检策略命中，即使置信度较高也进入人工复核。

Review 命令及权限：

| 命令 | 结果 | 必填字段 | 允许角色 |
|---|---|---|---|
| `acceptFinding` | `accepted` | 复核说明可选 | reviewer、scene_owner |
| `correctFinding` | `corrected` | 修正类型、结论、严重度、依据、原因 | reviewer、scene_owner |
| `rejectFinding` | `rejected` | 驳回原因 | reviewer、scene_owner |
| `markInsufficientData` | `insufficient_data` | 缺失材料和补采建议 | reviewer、scene_owner |
| `arbitrateReview` | 仲裁后的最终状态 | 分歧说明、最终结论 | arbitrator |

提交 Review 时重新验证 Finding 的 `row_version`、当前报告引用状态和操作者 scope。飞书卡片重复点击返回已处理结果；不得覆盖他人的较新决定。

### 5.6 报告状态机

```text
draft -> pending_review -> approved -> published -> archived
   |           |             |
   +-> void    +-> returned  +-> revoked
```

| 状态 | 说明 | 约束 |
|---|---|---|
| `draft` | AI 生成或人工修订的结构化草稿 | 必须标记“AI 分析草稿/开发验证” |
| `pending_review` | Finding 已复核，等待报告级复核 | 内容锁定，修改需退回 draft 并升版本 |
| `returned` | 需修改报告事实或表达 | 创建新 report version，不覆盖原版本 |
| `approved` | 已由批准人批准 | 固化事实 JSON、渲染文件哈希和最严格密级 |
| `published` | 已发布到受控目录或可访问位置 | 保存外部引用；不可覆盖，只能新版替代 |
| `revoked` | 发现权限、事实或发布错误后撤销 | 受控链接下线，保留审计与撤销原因 |
| `archived` | 保留期或项目结束后的归档态 | 只读 |
| `void` | 草稿废止 | 只读 |

发布前硬校验：

- 所有纳入报告的 Finding 已 `accepted/corrected`，或明确列入“数据不足”；
- 每条结论存在可访问的 Evidence、规则版本、适用范围和判断说明；
- 报告中的每个数值分数均关联有效 ScoreResult，并展示对应公式、公式权威来源定位、变量值、单位、代入式、逐项计算、舍入规则和结果；
- 候选分与复核分不得混淆，人工修正后报告只能以复核 ScoreResult 作为当前分数，同时保留候选分引用供审计；
- 报告密级不低于所有引用材料的最高密级；
- 发布人有目标目录和数据 scope 权限；
- 报告事实 JSON 与渲染文件哈希一致；
- 报告没有内部提示词、模型思维过程、密钥、临时路径或未脱敏个人信息。

### 5.7 飞书消息处理

```text
received -> deduplicated -> authorized -> routed -> processing -> replied
                      |            |            |
                      |            |            +-> failed -> retrying
                      |            +-> ignored
                      +-> denied
```

1. 以 `tenant_key + event_id` 和 `tenant_key + message_id` 双层唯一约束去重；
2. 验证租户、用户、群组、@状态、消息类型和资源权限；
3. 写 `channel_messages` 后调用业务 API；
4. 进度卡片使用 `workflow_run_id` 作为业务幂等关联；
5. 卡片失败降级为普通文本，不影响业务状态；
6. 撤回事件只对由该消息创建且仍可取消的 WorkflowRun 发出取消命令；
7. 网络重连、乱序和补发不得回退已完成状态。

## 6. 数据设计

### 6.1 数据库划分

企业版默认使用一个 PostgreSQL 集群、两个逻辑数据库（或由部署环境映射为两个 Schema）：

| 数据库/组件 | 内容 | 写入者 | 备份 |
|---|---|---|---|
| `imaging_business` | 身份、租户、来源台账、规则原子、TestRun、Workflow、Review、Report、任务、outbox、审计 | API、Worker、Scheduler | PITR、每日全量和恢复演练 |
| `imaging_knowledge` | 文档、章节、证据块、`tsvector`、可选 pgvector 和检索投影 | Knowledge Builder | 可由来源和业务库重建；保留当前及上一版 |
| Redis | Streams 唤醒、短期缓存、分布式锁、限流和 SSE fanout | API、Worker、Scheduler | 非事实数据；允许丢失并可重建 |
| S3 兼容对象存储 | 原始导出、上传、证据附件、报告和备份包 | Storage Adapter | 版本化、跨区域或公司备份策略 |

PostgreSQL 启用 TLS、`statement_timeout`、连接池、外键、行级锁和审计扩展；生产环境使用独立业务账号、最小权限和按需的 Row-Level Security。所有 migration 在事务中执行并记录 `schema_migrations`。应用启动时数据库版本高于代码支持版本则拒绝启动，低于版本则由显式迁移命令升级，生产启动不静默修改 Schema。

### 6.2 标识、时间与软删除

- 新实体 ID 使用 UUID v7 或 ULID，保证全局唯一和大致时间有序；全项目只选一种，建议 UUID v7。
- 企业级实体统一使用 PostgreSQL `uuid` 类型；所有租户级资源带 `tenant_id`，即使首期只有一个租户也不省略该字段。
- 稳定业务编码如 `KEP-PRE-001` 单独存 `code`，不作为外键主键。
- `created_at/updated_at` 使用 `timestamptz` 存 UTC；需要业务生效期的表另存 `effective_from/effective_to`。
- 正式资产不物理覆盖。撤销使用 `status/revoked_at`；临时上传按保留策略物理清理。
- JSON 字段使用 `jsonb` 存标准化 JSON，并在需要过滤的高频字段上建普通列和 GIN/表达式索引，不依赖运行时大量 JSON 扫描。
- 可变聚合根带 `row_version bigint`，所有命令更新使用乐观锁；高冲突任务使用短事务 `SELECT ... FOR UPDATE SKIP LOCKED`。
- `audit_events`、`workflow_events`、`agent_events` 和测量样本按月份预留分区策略，首期先启用索引和归档任务。

本章表格中的 `TEXT`、`INTEGER`、`JSON` 是领域字典的逻辑类型；PostgreSQL 实现映射为：实体 ID 使用 `uuid`，时间使用 `timestamptz`，可查询 JSON 使用 `jsonb`，计数/金额/时长使用明确的 `integer/bigint/numeric`，枚举使用 `text + CHECK` 或受控 enum migration。实现不得把所有字段退化为无约束 JSON。

### 6.3 来源与知识治理表

#### `sources`

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `id` | TEXT | PK |
| `source_type` | TEXT | `feishu_export/local/upload`；可选增强为 `feishu_wiki/feishu_drive` |
| `name` | TEXT | 非空 |
| `root_locator` | TEXT | 脱敏后的路径或飞书 locator |
| `owner_user_id` | TEXT | 可空，关联内部用户 |
| `classification` | TEXT | `S1/S2/S3/S4` |
| `whitelist_scope_json` | TEXT | 允许导入的来源、目录和格式范围 |
| `credential_ref` | TEXT | 仅可选 API 来源使用；本地导出为空 |
| `status` | TEXT | `active/paused/revoked` |
| `last_import_at` | TEXT | 最近成功导入时间，可空 |
| `last_source_review_at/next_review_at` | TEXT | 人工核对飞书原文和陈旧提醒 |
| `created_at/updated_at` | TEXT | 非空 |

索引：`(source_type,status)`、`owner_user_id`。`root_locator` 不得包含访问令牌。

#### `source_artifacts`

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `id` | TEXT | PK |
| `source_id` | TEXT | FK sources |
| `remote_id` | TEXT | 远程对象标识，可空 |
| `source_uri` | TEXT | 原飞书链接或原始来源定位，非空 |
| `source_version` | TEXT | 导出时确认的原文版本 |
| `source_bundle_id` | TEXT | 同一来源/版本的多格式导出归组 |
| `original_name` | TEXT | 非空 |
| `export_format` | TEXT | markdown/docx/pdf/xlsx/csv/pptx |
| `exported_by/exported_at` | TEXT | 导出责任和时间 |
| `content_type` | TEXT | MIME/逻辑类型 |
| `snapshot_uri` | TEXT | 受控存储 URI |
| `content_hash` | TEXT | SHA-256 |
| `size_bytes` | INTEGER | 非负 |
| `source_updated_at` | TEXT | 来源更新时间 |
| `classification` | TEXT | 继承或更严格 |
| `permission_scope_id` | TEXT | FK permission_scopes |
| `lifecycle_status` | TEXT | 见知识状态机 |
| `supersedes_id` | TEXT | FK self，可空 |
| `import_run_id` | TEXT | FK ingest_runs |
| `created_at` | TEXT | 非空 |

唯一约束：`(source_id, source_uri, source_version, content_hash)`；索引：`content_hash`、`source_bundle_id`、`lifecycle_status`、`supersedes_id`。

#### `knowledge_documents`

在现有检索 `documents` 之外保存治理字段：`id`、`source_artifact_id`、`retrieval_document_id`、`title`、`normalized_version`、`original_version`、`authority_level`、`publication_zone`、`effective_from`、`effective_to`、`lifecycle_status`、`permission_scope_id`、`owner_user_id`、`approved_by`、`approved_at`、`index_version`。

`publication_zone` 枚举：

- `official_rule`：正式规则区；
- `controlled_reference`：受控参考区；
- `case_evidence`：用例与证据区；
- `candidate_quarantine`：候选/隔离区；
- `evaluation_gold`：受控评测区，不进普通问答。

同一 `rule_family + scope + effective_time` 只能存在一条 `current` 正式基线；发现冲突时发布失败并生成 `governance_conflict`。

#### `authority_policies` 与 `governance_conflicts`

`authority_policies` 将第 8.1 节的来源权威关系结构化，字段包括：`id`、`knowledge_object_type`、`rule_family_id`、`authoritative_document_id`、`priority`、`scope_json`、`effective_from/to`、`status`、`approved_by/at`。同一对象和完全相同 scope 的生效策略 priority 不得并列。

`governance_conflicts` 保存：`id`、`conflict_type`、`object_type`、`object_ids_json`、`scope_json`、`detected_by_run_id`、`status(open/resolved/accepted_risk)`、`resolution`、`resolved_by/at`。正式规则冲突只能由有权限审批人解决；`accepted_risk` 不允许用于当前阈值、公式或准入线冲突。

#### `ingest_runs`、`parse_runs`、`knowledge_releases`

| 表 | 核心字段 | 用途 |
|---|---|---|
| `ingest_runs` | source_id、batch_manifest_hash、mode(manual/watch/api_optional)、started/finished、status、imported/changed/skipped/failed_count、error_summary | 本地导出批次导入审计；可选 API 同步复用同一发布链 |
| `parse_runs` | artifact_id、parser_name/version、provider_job_id、provider_request_id、request/response_hash、status、document/section/chunk/relation_count、result_storage_uri、source_locator_coverage、warnings_json | 解析可重复性、外部任务追踪和失败定位 |
| `knowledge_releases` | id、index_version、input_manifest_hash、status、degraded、current_flag、approved_by、published_at、previous_release_id、storage_uri | 知识投影发布和回退 |

`knowledge_releases.current_flag=1` 通过部分唯一索引保证最多一条。发布切换必须在单事务中清除旧 current 并设置新 current。

### 6.4 规则原子与场景模型

#### `rule_families`

保存规则家族，例如基础体验模型、KEP 场景、KEI 指标、KKEP/NSM 准入。字段：`id`、`code`、`name`、`description`、`owner_user_id`、`status`。

#### `rule_versions`

| 字段 | 说明 |
|---|---|
| `id` | PK |
| `rule_family_id` | FK |
| `version` | 规范版本，如 `V1.1` |
| `original_title` | 保留 `V1.01` 等来源标题 |
| `release_status` | `draft/candidate/published/superseded/revoked` |
| `effective_from/effective_to` | 生效范围 |
| `source_document_id` | 权威来源 |
| `supersedes_id` | 替代关系 |
| `approved_by/approved_at` | 准出信息 |
| `content_hash` | 结构化内容哈希 |

唯一约束：`(rule_family_id, version, content_hash)`。

#### `scenarios`

字段：`id`、`code`、`stage`、`name`、`user_scenario`、`operation_path_json`、`camera_entry`、`environment_json`、`status`、`valid_from/to`。`stage` 首期只允许 `pre_capture/capture`。

#### `experience_paths`

用一张表表达 KEP、KKEP、NSM 层级：`id`、`code`、`scenario_id`、`kep_code`、`is_kkep`、`is_nsm`、`selection_basis`、`rule_version_id`、`status`。不复制三套场景事实。

校验约束：`is_nsm=1` 时必须 `is_kkep=1`；任一 KKEP/NSM 必须存在 KEP；同一规则版本下 `kep_code` 唯一。

#### `metrics`

字段：`id`、`code`、`name`、`metric_type`、`unit`、`measurement_method`、`tool_name/version`、`sample_requirement_json`、`value_type`、`direction`、`status`。

`direction` 表示 `lower_is_better/higher_is_better/range/boolean/expert_review`，不包含具体阈值。

#### `rule_atoms`

| 字段组 | 字段 |
|---|---|
| 身份 | id、code、title、rule_family_id、rule_version_id、rule_type |
| 范围 | product_line、device_scope_json、software_scope_json、camera_entry、stage、scenario_id、environment_scope_json |
| 指标 | metric_id、measurement_method_snapshot、unit |
| 判定 | qualification_value、redline_value、segments_json、deduction_function_json、weight_value、cap_floor_json、grade_mapping_json |
| 公式 | formula_type、formula_expression、formula_display_text、variable_schema_json、unit_rules_json、rounding_rule_json、calculator_profile/version |
| 生命周期 | release_status、effective_from/to、supersedes_id |
| 证据 | source_document_id、source_locator_json、formula_source_locator_json、formula_quote_text、formula_quote_hash |
| 治理 | classification、permission_scope_id、owner_user_id、approved_by/at、content_hash |

数值统一保存 `numeric_value + unit` 或标准 JSON，禁止只存自然语言。`formula_display_text` 用于按原文口径展示，`formula_expression` 是经过审批的机器可执行表达式，二者必须通过同一公式来源和内容哈希绑定。`formula_source_locator_json` 至少能定位到文档章节、页面或表格页签/单元格；只有评论中的候选公式不得进入正式计算。

`segments_json`、`deduction_function_json`、`formula_expression` 和舍入规则进入正式区前必须通过 JSON Schema、变量/单位检查和权威文档中的确定性计算样例校验。系统可以计算单 KEI、单 KEP 和经批准的场景聚合候选分；未获得业务授权前不生成或发布整机正式总分。

#### `rule_case_mappings`

关联 `rule_atom_id`、`experience_path_id`、`test_case_id`、`mapping_type`、`valid_from/to`、`source_locator_json`、`status`。映射冲突和孤立 KEI 进入治理检查清单。

#### `test_cases`

字段：`id`、`code`、`name`、`scenario_id`、`experience_path_id`、`preconditions_json`、`steps_json`、`expected_result_json`、`sample_requirement_json`、`data_fields_json`、`source_document_id`、`source_locator_json`、`version`、`status(active/deprecated/candidate)`、`supersedes_id`、`classification`、`permission_scope_id`。测试表中“废弃”页签记录只能进入 `deprecated` 或候选区。

### 6.5 实验室结果与证据表

#### `test_runs`

核心字段：`id`、`revision_of_id`、`project`、`product`、`device_model`、`device_id_hash`、`software_version`、`build_no`、`os_version`、`app_package`、`app_version`、`scenario_id`、`operator_user_id`、`start_time/end_time/timezone`、`rule_version_id`、`index_version`、`classification`、`permission_scope_id`、`manifest_hash`、`status`、`row_version`。

唯一业务键不强制依赖文件名，建议为 `(project, device_model, build_no, case_id, start_time, revision_no)`。

#### `test_run_files`

字段：`id`、`test_run_id`、`logical_type`、`storage_uri`、`original_name`、`mime_type`、`size_bytes`、`sha256`、`parser_name/version`、`validation_status`、`error_code`、`retention_until`。

逻辑类型：`manifest/lab_workbook/lab_report/competitor_workbook/jira_export/screenshot/app_log/system_log/screen_recording/other`。后四类为可选附件。

#### `lab_result_packages` 与 `lab_result_imports`

`lab_result_packages` 字段：`id`、`test_run_id`、`package_version`、`lab_name`、`source_file_id`、`manifest_json/hash`、`mapping_version_id`、`import_status`、`classification`、`permission_scope_id`、`created_by/at`。`lab_result_imports` 保存每次解析尝试、解析器版本、输入哈希、统计、警告、错误和产物哈希；导入成功结果不可覆盖。

#### `lab_sheet_profiles`

字段：`id`、`package_id`、`sheet_name`、`sheet_index`、`visibility`、`detected_role`、`confirmed_role`、`role_status`、`header_row`、`used_range`、`formula_count`、`comment_count`、`mapping_confidence`、`review_status`、`reviewed_by/at`、`profile_json/hash`。

`confirmed_role`：`test_case_definition/measurement_result/competitor_result/historical_result/deprecated/candidate/ignored`。发现页签名称含“废弃”时默认 `deprecated`；当前本地样例中的“拍中竞品数据采集（废弃）”必须被硬排除。

#### `lab_field_mapping_versions`

字段：`id`、`mapping_code`、`version`、`workbook_signature`、`sheet_role`、`header_aliases_json`、`field_mapping_json`、`unit_mapping_json`、`required_fields_json`、`approved_by/at`、`status`、`supersedes_id`。字段映射必须版本化，未知列原样保留到 raw payload，不能静默丢弃。

#### `measurement_results` 与 `measurement_samples`

`measurement_results` 字段：`id`、`test_run_id`、`package_id`、`sheet_profile_id`、`test_case_id`、`tcid_raw`、`experience_path_id`、`metric_id`、`subject_role`、`device_model`、`software_version`、`build_no`、`environment_json/hash`、`measurement_method`、`collection_tool/version`、`value_type`、`raw_value_json`、`normalized_value_json`、`unit_raw`、`unit_normalized`、`sample_count`、`p50/p95/mean/stddev/min/max`、`validity_status`、`source_score`、`source_grade`、`source_rule_version`、`source_locator_json`、`source_hash`、`mapping_status`、`quality_status`、`content_hash`。

`measurement_samples` 字段：`id`、`measurement_result_id`、`sample_no`、`raw_value_json`、`normalized_value_json`、`unit`、`validity_status`、`source_locator_json`。若工作簿只有均值而无原始样本，允许保存汇总值，但必须标记 `samples_unavailable`，不能虚构样本。

#### `measurement_source_refs` 与 `data_quality_checks`

`measurement_source_refs` 关联测量结果和来源文件、页签、单元格/区域、公式、批注或报告页。`data_quality_checks` 字段：`id`、`test_run_id`、`measurement_result_id(nullable)`、`check_key`、`severity(blocker/warning/info)`、`status(pass/fail/not_available)`、`expected_json`、`actual_json`、`reason`、`source_locator_json`、`resolved_by/at`。

必须检查：必填字段、重复 TCID、KEP/KEI 唯一映射、页签状态、单位、值类型、样本要求、环境、公式可读性、来源定位、主体身份、竞品可比性、既有分与系统复算差异。源工作簿公式显示值仅作为 `source_score/source_value`，系统评分必须读取已批准 RuleAtom 复算。

#### `evidences`

字段：`id`、`test_run_id`、`evidence_type`、`source_kind`、`source_id`、`source_locator_json`、`excerpt`、`confidence`、`source_hash`、`classification`、`permission_scope_id`、`created_by_type/id`、`validation_status`。

`source_kind` 区分 `lab_result_cell/lab_report_section/jira_issue/optional_attachment/knowledge_document/review`。Evidence 在写入 Finding 前验证来源存在、哈希匹配、定位范围合法和调用者 scope；媒体时间段仅放在 `optional_attachment` 的 locator 中。

#### `issues` 与 `findings`

`issues` 是经复核可长期追踪的业务问题；`findings` 是某次 WorkflowRun 的候选结论。Finding 核心字段：`id`、`workflow_run_id`、`finding_type`、`title`、`conclusion`、`severity`、`risk_level`、`confidence`、`owner_domain_candidate`、`review_status`、`limitations_json`、`agent_run_id`、`row_version`。

多对多关联表：`finding_evidences`、`finding_rule_refs`、`finding_similar_issues`。所有正式 Finding 至少一条 Evidence 和一条有效 Rule Reference；“数据不足”例外，但必须记录缺失项。

### 6.6 工作流、Agent 与任务表

| 表 | 关键字段 |
|---|---|
| `workflow_runs` | id、test_run_id、workflow_id/version、snapshot_json/hash、state、current_node、progress、cancel_requested_at、started/finished、error_code、row_version |
| `workflow_node_runs` | workflow_run_id、node_key、attempt_no、state、input_ref/output_ref、lease_owner/until、heartbeat_at、started/finished、error_code |
| `agent_runs` | id、workflow_run_id、node_run_id、agent_id/version、skill_id/version、model/provider/version、tool_snapshot_hash、status、token/cost/duration、raw_response_ref、output_json/hash |
| `tool_runs` | id、agent_run_id、tool_name/version、arguments_hash、idempotency_key、status、duration_ms、result_ref/hash、error_code |
| `agent_events` | agent_run_id、sequence_no、event_type、payload_redacted_json、created_at |
| `jobs` | id、job_type、payload_ref、status、priority、available_at、attempt/max_attempts、lease_owner/until、heartbeat_at、idempotency_key、last_error_code |
| `outbox_events` | id、aggregate_type/id、event_type、payload_json、created_at、published_at、attempts |

唯一约束：`agent_events(agent_run_id,sequence_no)`、`jobs(idempotency_key)`、`tool_runs(idempotency_key)`。任务领取使用短事务更新 lease；Worker 崩溃后 lease 过期可重领。

#### `graph_relations`

字段：`id`、`from_type`、`from_id`、`relation_type`、`to_type`、`to_id`、`source_kind`、`source_id`、`source_locator_json`、`confidence`、`status(candidate/published/rejected/revoked)`、`version`、`permission_scope_id`、`classification`、`approved_by/at`、`valid_from/to`、`content_hash`。禁止无来源的 `published` 关系；关系权限取两端节点和来源中的最严格值。

### 6.7 评分、复核与报告表

#### `score_results` 与 `score_items`

`score_results` 表示一次完整、不可变、可复算的评分结果，字段包括：`id`、`workflow_run_id`、`test_run_id`、`result_role(candidate/reviewed)`、`score_scope(metric/kep/scenario/overall)`、`scope_object_id`、`rule_version_id`、`index_version`、`calculator_name/version/profile`、`input_hash`、`formula_set_hash`、`base_score`、`final_score`、`grade`、`calculation_status(calculated/score_unavailable/invalidated)`、`officiality(development_candidate/reviewed_candidate/formal)`、`limitations_json`、`supersedes_id`、`created_at`。

`formal` 必须受独立功能开关、正式评分授权和角色校验控制；首期默认最多生成 `reviewed_candidate`。

`score_items` 保存逐条 KEI/KEP 计算明细：`id`、`score_result_id`、`ordinal`、`rule_atom_id`、`metric_id`、`input_value_json`、`input_evidence_ids_json`、`formula_display_text`、`formula_expression_snapshot`、`formula_source_document_id`、`formula_source_locator_json`、`formula_quote_hash`、`variables_json`、`substitution_expression`、`raw_result_json`、`deduction_value`、`weight_value`、`weighted_result`、`rounding_rule_json`、`rounded_result`、`grade`、`status`、`error_code`。

`substitution_expression` 是确定性计算器根据公式和已校验变量生成的“代入式”，例如展示为“原公式 -> 变量值 -> 代入式 -> 原始结果 -> 舍入结果”。它不能由 Agent 自由编写，必须可由 `formula_expression_snapshot + variables_json` 重新计算得到同一结果。

评分可追溯链为：

```text
ScoreResult
  -> ScoreItem
      -> RuleAtom
          -> RuleVersion
          -> Formula source Document + chapter/page/sheet/cell
      -> MeasurementResult
          -> Source workbook/report + sheet/cell/page locator
          -> optional Evidence attachment
      -> Calculator version + substitution + rounding
```

候选分和复核分均不可覆盖。人工修正指标、Evidence 或规则选择后创建新的 `reviewed` ScoreResult；旧结果保留并通过 `supersedes_id` 关联。

| 表 | 关键字段 |
|---|---|
| `reviews` | id、target_type/id、reviewer_user_id、decision、correction_json、reason、source_channel、created_at、target_row_version |
| `reports` | id、workflow_run_id(nullable)、comparison_study_id(nullable)、template_version_id、current_version_id、status、classification、permission_scope_id、row_version；workflow/comparison 二选一 |
| `report_versions` | id、report_id、version_no、facts_json/hash、render_manifest_json/hash、watermark_text、created_by、created_at、supersedes_id |
| `report_render_outputs` | id、report_version_id、format(html/pdf)、storage_uri、content_hash、asset_manifest_json/hash、csp_hash、renderer_name/version、created_at |
| `report_approvals` | report_version_id、approver_user_id、decision、reason、created_at |
| `report_publications` | report_version_id、target_type、target_locator、published_by/at、external_ref、status、revoked_at/reason |

`facts_json` 是唯一事实源，渲染产物可以重建。批准后该 version 的事实和渲染哈希不可变。

报告事实 Schema 至少包含：

```json
{
  "schemaVersion": "1.0",
  "metadata": {
    "project": "...",
    "deviceModel": "...",
    "buildNo": "...",
    "scenario": "pre_capture",
    "testTime": "...",
    "ruleVersion": "V1.1",
    "indexVersion": "...",
    "dataCompleteness": "complete|partial|insufficient"
  },
  "summary": {
    "conclusion": "...",
    "riskLevel": "medium",
    "blockers": [],
    "needsConfirmation": []
  },
  "overallDecision": {
    "status": "go|no_go|pending",
    "ruleAtomIds": ["..."],
    "reviewedScoreResultIds": ["..."],
    "approvalId": "...",
    "reasonCodes": ["..."]
  },
  "indicatorAchievement": {
    "nsm": {"total": 0, "failed": 0, "scoreResultIds": []},
    "kkep": {"total": 0, "failed": 0, "scoreResultIds": []},
    "kep": {"total": 0, "failed": 0, "scoreResultIds": []}
  },
  "issueSummary": {
    "jiraImportBatchId": "...",
    "imported": 118,
    "included": 117,
    "excluded": [{"jiraIssueId": "...", "reasonCode": "..."}],
    "byPriority": {},
    "byRisk": {},
    "topScenarios": []
  },
  "comparisonSummary": {
    "comparisonRunId": "...",
    "subjectIds": ["..."],
    "overallResultIds": ["..."],
    "advantageResultIds": [],
    "gapResultIds": [],
    "visualizationSpecIds": []
  },
  "scores": [{
    "scoreResultId": "...",
    "resultRole": "reviewed",
    "scoreScope": "kep",
    "scopeCode": "KEP-PRE-001",
    "finalScore": 88,
    "grade": "good",
    "officiality": "reviewed_candidate",
    "items": [{
      "ruleAtomId": "...",
      "formula": "权威文档中的公式展示文本",
      "formulaSource": {
        "documentId": "...",
        "locator": {"section": "...", "page": null, "sheet": null, "cellRange": null}
      },
      "variables": {"measuredValue": {"value": 1850, "unit": "ms"}},
      "substitution": "基于结构化公式生成的代入式",
      "result": {"raw": 88, "rounded": 88}
    }]
  }],
  "findings": [{
    "findingId": "...",
    "reviewStatus": "accepted",
    "measurementResultIds": ["..."],
    "evidenceIds": ["..."],
    "ruleAtomIds": ["..."],
    "limitations": []
  }],
  "reviewRecordIds": ["..."],
  "narratives": {
    "userPerspective": "...",
    "limitations": []
  },
  "generatedAt": "..."
}
```

上述数值仅用于说明报告 Schema，不代表任何现行 KEP/KEI 公式、阈值或得分。渲染器不得自行增删事实，只负责排序、格式和可访问链接生成。

#### 6.7.1 对比分析表

| 表 | 关键字段 |
|---|---|
| `comparison_studies` | id、study_type、title、baseline_subject_id、scenario_scope_json、metric_scope_json、rule_strategy、canonical_rule_version_id、state、permission_scope_id、classification、revision_of_id、row_version、created_by/at |
| `comparison_subjects` | id、study_id、role(baseline/candidate/competitor)、product、model、software_version、build_no、metadata_json、ordinal |
| `comparison_subject_test_runs` | subject_id、test_run_id、selection_reason、included_by/at |
| `comparison_runs` | id、study_id、workflow_version、snapshot_json/hash、state、current_node、progress、started/finished、error_code |
| `comparability_checks` | id、comparison_run_id、scope_type/id、check_key、subject_values_json、status(pass/warn/fail/not_available)、conversion_json、reason |
| `comparison_results` | id、comparison_run_id、scope_type(metric/kei/kep/scenario/overall)、scope_object_id、canonical_rule_version_id、values_json、delta_json、rank_json、statistics_json、normalization_status、limitations_json、content_hash |
| `comparison_result_refs` | comparison_result_id、subject_id、test_run_id、score_result_id、score_item_id、metric_id、evidence_id、jira_issue_id、ref_role |
| `visualization_specs` | id、comparison_run_id、chart_type、title、dataset_json/hash、encoding_json、interaction_json、fallback_table_json/hash、status |

`comparison_results` 不复制或覆盖 ScoreResult。`values_json` 对每个主体保存原始指标、原始分、归一化分、单位和数据完整性；所有差值从同一 ComparisonRun 快照确定性计算。图表和精确值表只读取 ComparisonResult，禁止分别生成两套数值。

#### 6.7.2 Jira 问题与证据关联表

| 表 | 关键字段 |
|---|---|
| `jira_import_batches` | id、source_artifact_id、manifest_hash、mapping_version、state、row_count、warning_count、imported_by/at |
| `jira_issues` | id、issue_key、project_key、summary、description、status、priority、issue_type、affected_versions_json、fix_versions_json、components_json、labels_json、assignee_ref、reporter_ref、created/updated/resolved_at、source_uri、source_hash、classification、permission_scope_id |
| `jira_comments` | id、jira_issue_id、external_id、author_ref、body、created/updated_at、source_locator_json、content_hash |
| `jira_attachments` | id、jira_issue_id、file_name、media_type、size、storage_uri、content_hash、source_locator_json、classification |
| `issue_evidence_links` | id、jira_issue_id、evidence_id、test_run_id、match_method(explicit_id/time_hash/metadata/semantic/manual)、confidence、status(candidate/confirmed/rejected/revoked)、source_locator_json、reviewer_user_id、reviewed_at、reason |

Jira 首期输入为业务侧导出的 CSV/XLSX 和附件目录，字段映射采用版本化配置。问题描述、评论和附件可参与分析，但语义相似只能产生 candidate；只有显式编号/哈希规则或人工确认后的关联才能作为报告中的正式问题证据关系。

#### 6.7.3 HTML 报告模板表与接入处理

| 表 | 关键字段 |
|---|---|
| `report_templates` | id、template_code、name、business_owner、status(received_reference/mapping_draft/validation/approved/active/retired)、default_output_format、classification、permission_scope_id |
| `report_template_versions` | id、template_id、version_no、source_artifact_id、source_hash、template_format、schema_json、required_sections_json、field_mapping_json、dom_slot_spec_json、renderer_profile_json、dependency_manifest_json、security_policy_json、validation_status、approved_by/at |
| `report_render_jobs` | id、report_version_id、template_version_id、facts_hash、renderer_version、state、output_uri/hash、validation_result_json、started/finished |

已登记 HTML 参考报告：`CN7c_影像体验测试报告.html`，SHA-256 为 `9C3DFF771BF3EBD4B61C9B841FE26F30973DF842F99294A91E94C08984AD2BC4`。它包含 CN7c/Reno15 实际值、GO/NO GO、117 条问题口径、7 段脚本、3 个 Chart.js canvas、7 张表、2 个公网 CDN 依赖和浏览器内编辑/下载逻辑，且没有机器占位符。因此首个版本状态为 `received_reference`，不是 `approved/active`。

模板蒸馏产生新的不可变安全版本，原文件不修改。`required_sections_json` 初始包含：`report_metadata/overall_decision/indicator_achievement/blocker_scenarios/issue_distribution/competitor_comparison/user_perspective/audit_appendix`。`dom_slot_spec_json` 为每个字段定义稳定 slot key、内容类型、允许为空、重复集合、数据源、格式和权限，不依赖原 HTML 的 CSS 层级或文本查找。核心 slot 至少包括：

| Slot 组 | 事实来源 |
|---|---|
| 标题、项目、测试人、负责人、版本、日期、规则版本 | TestRun、LabResultPackage、Review/Report metadata |
| GO/NO GO、NSM/KKEP/KEP 状态 | 已批准准出规则 + reviewed ScoreResult；无批准规则时只显示“待判定” |
| 产品/竞品总分、差值、优势/劣势 KEP | ComparisonResult |
| Blocker/Critical/Major、Must/Often、TOP 场景 | 冻结 JiraImportBatch 的确定性聚合 |
| KEP 柱状图、优先级/风险饼图 | VisualizationSpec + datasetHash |
| 用户视角总结 | 受 Schema 约束的 Agent 叙述，引用已校验事实 |
| 公式、Evidence、Jira、复核和发布审计 | ScoreItem、Evidence、IssueEvidenceLink、Review、ReportApproval |

安全模板必须移除 `contenteditable`、另存下载脚本、任意内联事件处理器和模板内硬编码业务数组；只允许批准的渲染模块。Chart.js 4.4.1 和 chartjs-plugin-datalabels 2.2.0 当前来自公网 CDN，正式模板不得运行时联网，需下载到受控静态资源、校验许可证和哈希并纳入依赖清单/CSP。HTML 输出使用严格 CSP，禁止 `eval`、远程脚本、未批准 inline script 和任意 HTML 注入。

系统内置 `generic-comparison-draft` 继续作为降级模板。HTML 模板只有完成字段字典、117/118 问题差异解释、样例 facts 映射、未映射硬编码扫描、DOM 快照、离线图表、HTML 消毒、浏览器/PDF 渲染和业务负责人批准后，才能设为 `approved/active`。

LLM 只填写允许的叙述字段；项目、版本、分数、公式、Evidence、Jira、图表、表格和 GO/NO GO 由 `facts_json` 与确定性规则填充。模板中无法映射的必填 slot、遗留样例产品名/版本/数值、数据集哈希不一致或外部网络请求都会使渲染任务失败。浏览器内人工编辑不进入报告事实源；任何正式修改必须回到结构化事实或创建新 ReportVersion。

### 6.8 对话、权限、通道与审计表

| 表 | 用途 |
|---|---|
| `conversations` | id、owner_user_id、title、status、source_channel、classification、permission_scope_id、last_message_at、row_version、created_at、archived_at |
| `conversation_messages` | id、conversation_id、role、message_type、content_json、status、classification、permission_scope_id、correlation_id、created_at；不保存模型思维过程 |
| `message_artifacts` | message_id、artifact_type、resource_type/id、display_json、permission_scope_id；关联 TestRun、WorkflowRun、ComparisonStudy、ComparisonRun、Evidence、ScoreResult、ComparisonResult、JiraIssue、Report 或 Knowledge Document |
| `users` | 内部用户、状态、显示名；不保存飞书令牌 |
| `roles`、`user_roles` | 固定首期角色和有效期 |
| `permission_scopes` | 可访问的密级、项目、场景、来源和文档集合 |
| `resource_acl` | 资源到用户/角色/scope 的显式授予 |
| `channel_bindings` | `tenant_key + user_open_id` 到内部用户映射 |
| `channel_messages` | 消息去重、会话、关联任务和处理状态 |
| `channel_actions` | 卡片动作幂等、操作者、前后状态和结果 |
| `audit_events` | 只追加安全与业务审计 |
| `state_transitions` | 聚合对象状态迁移历史 |

审计事件不记录密钥、完整消息正文、完整模型输入或受限原文；必要内容保存为受控引用和哈希。

`permission_scopes` 至少包含 `id/name/classification_clearance/project_ids_json/scenario_ids_json/source_ids_json/document_ids_json/valid_from/to/status`。scope 合并采用交集，不采用并集；资源未配置 scope 时默认拒绝，而不是视为公共资源。

`conversation_messages.role` 仅允许 `user/assistant/business_event`。`assistant` 保存经过输出校验和权限裁剪的结构化回答，`business_event` 保存可公开的工作流状态摘要；模型原始响应、思维过程、系统提示词和完整 Tool 上下文不写入对话表。会话归档不级联删除已创建的 TestRun、WorkflowRun、Review、ScoreResult 和 Report。

### 6.9 关键索引与约束

- 所有外键列建立索引；所有状态队列建立 `(status, available_at/updated_at)` 索引。
- `rule_atoms` 建 `(rule_version_id, scenario_id, release_status, effective_from, effective_to)`。
- `test_runs` 建 `(project, build_no, scenario_id, status)`。
- `lab_sheet_profiles` 建 `(package_id,sheet_name)` 唯一约束和 `(confirmed_role,role_status)` 索引。
- `measurement_results` 建 `(test_run_id,test_case_id,metric_id,subject_role)`、`content_hash` 和 `(quality_status,mapping_status)` 索引。
- `measurement_source_refs` 建 `(measurement_result_id)` 和 `(source_file_id,sheet_name,cell_range)` 索引。
- `data_quality_checks` 建 `(test_run_id,severity,status)` 和 `(measurement_result_id,check_key)`。
- `evidences` 建 `(test_run_id, evidence_type)` 和 `(source_kind,source_id)`。
- `findings` 建 `(workflow_run_id, review_status, risk_level)`。
- `score_results` 建 `(workflow_run_id, result_role, score_scope, scope_object_id)` 和 `(test_run_id, rule_version_id, calculation_status)`。
- `score_items` 建 `(score_result_id, ordinal)`、`rule_atom_id` 和 `formula_source_document_id`；同一 ScoreResult 的 ordinal 唯一。
- `graph_relations` 建 `(from_type,from_id,status)` 和 `(to_type,to_id,status)`。
- `audit_events` 建 `(actor_user_id,created_at)`、`(resource_type,resource_id,created_at)`。
- `conversations` 建 `(owner_user_id,status,last_message_at)`；`conversation_messages` 建 `(conversation_id,created_at,id)`；`message_artifacts` 建 `(resource_type,resource_id)`。
- S3 资源不得通过无 permission scope 的记录进入索引；migration 和发布审计检查非空约束。

### 6.10 数据保留建议

| 数据 | 建议策略 |
|---|---|
| 实验室原始结果包、报告和可选附件 | 按公司策略和项目要求；默认试点结束后 180 天复审 |
| 临时飞书下载文件 | 处理成功后 24 小时内清理，失败最多保留 7 天供排查 |
| 当前与上一版知识索引 | 始终保留；更老索引可重建则清理 |
| 来源快照、审批、规则版本 | 按正式知识资产长期保留 |
| Agent 原始响应 | 受控保存 30 至 90 天，结构化输出和审计长期保留 |
| 报告批准版本 | 按项目和质量体系要求，不得短于引用材料要求 |
| 审计日志 | 至少 1 年或按公司安全规范从严 |

正式期限由信息安全和业务负责人确认，配置不得缩短来源材料要求。

## 7. 实验室结果包设计

### 7.1 目录规范

```text
<lab-result-package>/
  manifest.json
  results/
    lab-results.xlsx
  reports/
    lab-report.pdf
  attachments/
    screenshots/
    logs/
    recordings/
```

首期允许直接导入单个 XLSX/CSV，并在导入向导中补充 manifest 字段；批量交付时使用上述目录。目录名和文件名只作展示，解析依赖 manifest 中的显式条目。ZIP 解压必须防止路径穿越、符号链接逃逸、压缩炸弹和文件数量攻击；解压目标使用随机受控目录。

### 7.2 manifest v1

```json
{
  "schemaVersion": "1.0",
  "testRun": {
    "project": "CN7C",
    "product": "candidate-product",
    "deviceModel": "CN7C",
    "softwareVersion": "V1.1",
    "buildNo": "20260730.1",
    "osVersion": "Android 15",
    "app": {
      "name": "Camera",
      "package": "com.example.camera",
      "version": "1.0.0"
    },
    "scenario": "pre_capture",
    "lab": "internal-imaging-lab",
    "operator": "internal-user-id",
    "testTime": "2026-07-30T08:00:00+08:00",
    "timezone": "Asia/Shanghai"
  },
  "files": [
    {
      "path": "results/lab-results.xlsx",
      "logicalType": "lab_workbook",
      "sha256": "<64 hex chars>"
    }
  ],
  "mappingProfile": "lab-workbook-v1",
  "ruleVersion": "V1.1",
  "sheetOverrides": {
    "拍前用例": "test_case_definition",
    "数据采集（拍前+拍后图库用例）": "measurement_result",
    "拍中竞品数据采集（废弃）": "deprecated"
  },
  "classification": "S2"
}
```

`sheetOverrides` 是经用户确认的显式覆盖，不允许解析器自行把 `deprecated` 改为有效。当前本地工作簿可作为首个 mapping fixture，但它同时包含模板、真实结果、历史/废弃页签和候选批注，不能整体标记为正式结果集。

### 7.3 校验顺序

1. ZIP/目录安全检查；
2. manifest JSON Schema 和版本检查；
3. 相对路径规范化，拒绝绝对路径、`..`、设备路径和符号链接；
4. 文件存在、文件数、单文件和总大小限制；
5. 扩展名、MIME 和 magic bytes 一致性；
6. SHA-256 校验；
7. TestRun 元数据、主体身份、规则版本、场景和值域校验；
8. 工作簿页签画像、角色识别和废弃页签硬排除；
9. 表头/字段映射、TCID/KEP/KEI 映射和来源单元格定位；
10. 单位、值类型、样本要求、环境、重复记录和空值校验；
11. 用户/群组、项目、场景和密级权限；
12. 适配器可用性；未知格式标为 `unsupported`，不交给模型猜测。

默认限制应配置化并记录在 `.env.example`：上传总大小、单文件大小、文件数量、解压倍率、工作表数量、单表行列数、公式/批注数量和保留时长。开发默认值不得被视为公司正式安全阈值。

### 7.4 工作簿页签角色与字段映射

页签角色解析按以下优先级执行：

1. manifest 中已批准的 `sheetOverrides`；
2. 与工作簿签名匹配的 `lab_field_mapping_version`；
3. 页签名和表头的确定性规则；
4. 低置信度或冲突项进入人工确认，不调用大模型直接裁决。

当前样例的首期角色基线：

| 页签 | 建议角色 | 准入说明 |
|---|---|---|
| 加密标识 | `ignored` | 仅保留来源，不作为用例或测量值 |
| 拍中用例（勿动~） | `test_case_definition` | 解析 TCID、步骤、标准和样本要求，不直接作为结果 |
| 拍中竞品数据采集（废弃） | `deprecated` | 禁止进入当前评分、对比和报告 |
| 拍前用例 | `test_case_definition` | 解析正式/候选状态并与当前规则核对 |
| 数据采集（拍前+拍后图库用例） | `measurement_result` | 可导入结果，但必须完成主体、环境和字段映射 |
| 拍后用例 | `test_case_definition` | 首期非核心范围可保留，默认不进入首期评分 |
| 拍后竞品数据采集 | `competitor_result` | 仅在可比性校验通过后进入横向对比 |
| Sheet8 | `candidate` | 结构像紧凑结果样例，需业务确认后才能转正式角色 |

字段映射必须至少覆盖：`TCID/用例名称/KEP/KEI/前置条件/步骤/标准/环境/执行方式/样本数/主体机型/软件版本/空载值/长衰值/单位/主观结论/源分/公式单元格`。原始值、显示值和公式三者分开保存；合并单元格按锚点展开时保留原始区域。单元格批注和备注生成 `candidate_governance_item`，必须经规则负责人确认后才能变成规则变更。

## 8. 知识构建与检索设计

### 8.1 权威来源策略

首期正式技术基线：

| 对象 | 当前权威来源 | 检索角色 |
|---|---|---|
| 总体模型、术语、测试与验收 | 2026 年 7 月 V1.1 白皮书 | 当前正式规则 |
| KEP 场景 | “融合后的 KEP（最终采纳）”V1.0 表 | 当前场景主数据 |
| KEP/KEI V1.0 白皮书 | 2026-05-25 版本 | 历史基线 |
| KKEP/NSM | KKEP & 北极星指标文档 | 当前核心子集与准入层，S3 |
| 用例与数据采集 | 测试用例/数据采集表 | 运行资产，按页签状态 |
| Jira 统计 | 拍前 Jira 统计 | 历史证据 |
| 方法论与过程 | 打分模型建立工作台 | 受控参考 |
| PPT 汇报 | 质量专题分享 | 历史解读 |

该表进入 `authority_policies` 配置和人工批准数据，不硬编码在 prompt 中。规则版本切换通过知识发布流程完成。

### 8.2 受控本地导出与 Source Artifact

首期来源主链为“人工从飞书导出 -> 本地批次登记 -> 不可变 Source Artifact -> 候选发布”，不获取个人飞书 Cookie、OAuth Token 或浏览器登录态。

推荐目录：

```text
data/knowledge_import/inbox/<exportBatchId>/
  manifest.json
  files/
    <document>.md
    <document>.docx
    <document>.pdf
    <workbook>.xlsx
    <sheet>.csv
```

`manifest.json` 至少包含：

```json
{
  "schemaVersion": "1.0",
  "exportBatchId": "uuid-v7",
  "exportedAt": "2026-07-28T00:00:00Z",
  "exportedBy": "internal-user-id",
  "items": [{
    "path": "files/document.docx",
    "sourceUri": "https://example.feishu.cn/wiki/authorized-source",
    "sourceObjectId": "optional-feishu-token",
    "originalTitle": "原始标题",
    "sourceVersion": "V1.1",
    "exportFormat": "docx",
    "classification": "S2",
    "publicationZone": "official_rule",
    "sha256": "<64 hex chars>",
    "notes": ""
  }]
}
```

导入流程要求：

- 资料导出人必须确认自己有权访问和下载源文件；系统只校验导出清单，不能替代飞书权限判断；
- 导入器校验批次目录、相对路径、扩展名、MIME、大小、SHA-256、重复文件、密级和来源链接；
- 文件复制到不可变 Source Artifact 快照区后才开始解析，原始 inbox 文件不作为长期事实源；
- 同一来源和版本同时导出 Markdown、DOCX、PDF 时，通过 `sourceUri + sourceVersion` 归为同一个 `source_bundle_id`：Markdown/DOCX 作为结构化主文本，PDF 作为版式和页码核对证据，不生成三份等权知识；
- XLSX 是表格主快照，CSV 作为单页签补充或交换格式；两者内容冲突时进入候选冲突，不自动选择；
- 评论、批注、隐藏页签、合并单元格、公式和显示值不能静默丢失。若导出格式不包含评论，使用来源清单或独立变更候选文件补充；
- `废弃/勿动/上一代/候选` 等状态先进入候选字段，需审批确认；
- 导入失败或新批次校验失败时保留上一版索引；状态页显示最后导出时间、最后导入时间、复核截止时间和陈旧提醒；
- 系统不宣称自动知道飞书原文是否变化。知识管理员按复核周期检查原文，更新时重新导出，生成新哈希和 `supersedes` 关系。

现有飞书 Wiki/Drive 适配器保留但首期默认关闭。只有人工导出成本被数据证明不可接受时，才通过 ADR 启用飞书 API；启用后仍必须进入相同的 Source Artifact、候选审批和知识发布流程。

### 8.3 解析层次

| 层 | 内容 | 用途 |
|---|---|---|
| L0 Document | 标题、版本、来源、摘要、权限、状态 | 找入口和过滤 |
| L1 Section | 章节、表格块、页签、页面 | 结构浏览和候选定位 |
| L2 Domain Object | 规则原子、场景、指标、用例、问题 | 精确业务查询 |
| L3 Evidence Chunk | 可引用原文、行/页/单元格定位 | 举证和解释 |

规则问答优先 L2，再用 L3 补来源。开放背景问题可从 L0/L1 开始。禁止只靠向量片段推断当前阈值或公式。

### 8.4 解析与切片规则

- 通用知识文档先通过 `CompanyKnowledgeGateway` 检索；只有公司服务无法覆盖的格式或定位要求，才通过 `ParserGateway`/`ChunkingGateway` 调用 Document Mind/OpenSearch。
- 外部服务必须返回结构化 Chunk，并保留标题路径、页码、段落/表格类型、原始定位；扫描 PDF 必须返回 OCR 状态、置信度和可选 bounding box。
- 外部服务返回的 Chunk 只进入候选区；系统校验文件哈希、Chunk 覆盖率、重复率、定位有效性、表格完整性、字符丢失和输出 Schema 后才允许进入 Knowledge Release。
- XLSX/CSV 实验室结果不交给通用分块 API 推断业务语义。页签、表头、逻辑记录、公式、批注、合并单元格和来源坐标仍由领域适配器确定性解析。
- 表格中的每条正式规则/用例转换为独立 L2 Domain Object；外部分块结果只能补充 L3 Evidence，不得自动生成或更新正式 RuleAtom。
- 评论/批注作为独立候选证据，默认 `candidate_quarantine`；日志/测试数据按 TestRun 形成 Evidence，不进入普通文档知识。
- LabResultPackage 的 MeasurementResult、样本和规则映射以结构化记录为事实；只为摘要、异常、质量阻断和来源单元格生成可检索 Evidence Chunk。
- Jira 的标题、正文、评论和附件说明可以调用外部分块服务，但必须保留 issue key、评论作者、时间和权限；候选关联仍由 `IssueEvidenceLink` 复核。

每个 Chunk 保存 `content_hash`、父对象、定位、发布区、规则版本、适用范围和 permission scope。

#### 8.4.1 已选 ParserProvider 与 ChunkingProvider

正式调用链：

```text
Source Artifact
  -> DocMindParserAdapter
  -> Document Mind SubmitDocParserJobAdvance（本地文件流）
     或 SubmitDocParserJob（URL/受控 OSS）
  -> QueryDocParserStatus
  -> GetDocParserResult（增量获取）
  -> 原始 JSON + 标准化 DocumentModel + Markdown + source locators
  -> OpenSearchChunkingAdapter
  -> POST {host}/v3/openapi/workspaces/{workspace_name}/document-split/ops-document-split-001
  -> candidate chunks/nodes/rich_texts/sentences
  -> Schema/覆盖率/重复率/定位/权限校验
  -> Knowledge Release
```

Document Mind 接入约束：

- 使用原生 OpenAPI，通过 Python `httpx` 封装签名请求（或经安全审核的阿里云 Python SDK）；服务地址默认 `docmind-api.cn-hangzhou.aliyuncs.com`，IPv6 使用 `docmind-api-dualstack.cn-hangzhou.aliyuncs.com`，Region/Endpoint 必须配置化；
- 使用 RAM 最小权限和 Credential Provider，不在配置、日志或数据库保存明文 AccessKey；生产不得授予应用长期主账号密钥；
- 原生大模型版接口是异步服务，Worker 保存 Provider Job ID，轮询状态或启用经验证的事件回调，完成后分页/增量拉取结果；
- 已验证的通用格式包括 PDF、Word、PPT/PPTX、XLS/XLSX/XLSM、JPG/JPEG/PNG/BMP/GIF、Markdown、HTML、EPUB、MOBI、RTF、TXT；音视频能力不进入首期主链；
- 单文档接口上限按官方当前契约为 150 MB、1.5 万页，单张图片 20 MB；项目本身必须配置更保守的上传上限并在提交前校验；
- 解析结果只允许在处理结束后 24 小时内查询，Worker 必须在成功后立即把原始响应、Markdown、布局坐标和哈希固化到项目对象存储，不能把 Provider 临时结果地址作为长期证据；
- 需要表格 HTML、公式或 VLM 增强时显式设置版本化 profile；增强选项不得由用户输入直接透传，profile 变更必须触发金标回归；
- 优先采用用户 OSS 托管和最小目录授权。官方当前明确支持杭州同 Region OSS 内网流量；其他 Region 或 S3/S4 全链路私网未获书面确认前禁止发送真实受限文件。

OpenSearch 文档切片接入约束：

- 使用服务 ID `ops-document-split-001`，通过 Python `httpx.AsyncClient` 以 `Authorization: Bearer <API-KEY>` 和 HTTPS 调用；`host`、`workspace_name`、API Key 引用和 VPC/公网地址均配置化；
- 只接受标准化的 `text/html/markdown` 字符串，不直接上传 PDF/DOCX/PPTX/XLSX；请求体最大 8 MB，超限内容必须按已验证章节边界拆批，禁止按任意字节截断；
- 默认 QPS 为 2，M1 POC 前申请满足批量构建的配额。429 遵循 `Retry-After`，不得用无界并发规避配额；
- `strategy.max_chunk_size/compute_type/need_sentence` 形成版本化 profile；输出 `chunks/nodes/rich_texts/sentences` 全量保存到候选区，不能只保留最终文本而丢失父子关系；
- 同 Region 部署优先使用 OpenSearch VPC HTTPS 地址。公网调用只允许批准密级，且必须满足不训练、可删除、传输加密和审计要求。

Document Mind/OpenSearch 当前状态为“设计选定、待账号真实调用门禁”。账号未开通、配额未批准或真实 POC 未通过时使用同契约 FakeProvider，不得以文档存在性替代生产可用性验收。正式实验室 XLSX/CSV 即使格式被 Document Mind 支持，也仍由领域适配器确定性解析；Document Mind 结果只可补 L1/L3 版面与证据。

#### 8.4.2 向量索引与 Provider API 边界

- 企业版建立向量索引，但首期不部署独立向量数据库；在 `imaging_knowledge` PostgreSQL 中启用 pgvector，向量与 `chunk_id/indexVersion/permission_scope_id/publication_zone/embedding_model/embedding_hash` 同步保存；
- 初期使用 pgvector HNSW 索引，结构化过滤和 FTS 先执行，向量只作为语义候选补充；规则原子、测量结果、评分和审计事实不依赖向量命中；
- TypeScript `@knowledge/core` 的本地 SQLite/FTS5/sqlite-vec 仅用于开发 fixture 和离线回归；生产由 `knowledge_core` 通过 RetrievalStore 适配到 PostgreSQL FTS/pgvector；
- 解析和分块分别通过版本化 `ParserGateway`、`ChunkingGateway` 调用已选 Provider。每次调用保存 `provider/provider_api_version/model_or_profile/job_id/request_id/request_hash/response_hash/content_hash/source_locator_json/result_storage_uri`，保证结果可审计、可比较和可重新构建；
- 外部 Embedding API 当前为 `candidate_disabled`，首期允许只运行 FTS；未来经 ADR 启用后必须异步批量、限流、重试并记录 `embedding_model/embedding_dim/request_id`，模型不可用时保留 FTS 降级；
- 只有在向量规模、写入吞吐、跨区域或独立扩缩容需求超过 PostgreSQL 能力时，才通过 `VectorStore` 接入 Qdrant/Milvus/Elasticsearch 等独立服务；切换不得改变 Chunk、权限和 `indexVersion` 契约。

`ParserGateway`、`ChunkingGateway` 按文件类型、密级、租户和场景路由 Provider。S3/S4 内容默认禁止发送到公网 API，只允许公司批准的私有端点、专属实例或本地化部署；S1/S2 也必须满足不用于训练、可删除、区域合规、传输加密和审计要求。外部服务不直接写正式知识发布状态，只生成候选解析/切片结果，由 Knowledge Release 流程完成校验、审批和索引切换。

### 8.5 查询规划

请求最小结构：

```json
{
  "query": "当前拍前相机启动时延规则是什么",
  "scope": {
    "scenario": "pre_capture",
    "productLine": null,
    "deviceModel": null,
    "cameraEntry": "system_camera",
    "effectiveAt": "2026-07-28T00:00:00Z",
    "publicationZones": ["official_rule"],
    "permissionScopeIds": ["scope-id"]
  },
  "execution": {
    "mode": "lookup",
    "strategy": "rule_first",
    "entryLayer": "L2"
  },
  "budget": {
    "maxCandidates": 20,
    "maxEvidenceChunks": 8,
    "maxDurationMs": 2000
  }
}
```

查询流程：

1. 验证用户、scope 和 query 大小；
2. 识别精确 ID、规则/用例/问题类型、场景和时间；
3. 服务端注入权限 scope，忽略客户端扩大权限的字段；
4. 结构化查询当前规则原子和显式关系；
5. FTS 检索权威文档、章节和证据；
6. pgvector 可用且预算允许时补充语义候选；
7. 使用确定性融合排序；
8. 执行版本、适用、权限、发布状态和冲突检查；
9. 返回候选、证据、`indexVersion`、trace、降级和冲突信息。

### 8.6 融合排序

首期采用可解释的加权 Reciprocal Rank Fusion，不让模型自由改分：

```text
score = 0.45 * RRF(rule_or_structure_rank)
      + 0.30 * RRF(fts_rank)
      + 0.15 * RRF(vector_rank)
      + 0.10 * authority_scope_bonus
```

- 不存在向量时，将向量权重按比例分配给结构和 FTS，并标记 `degraded=false`，因为向量是可选增强；
- 向量配置存在但服务失败时标记 `degraded=true` 和 fallback；
- 外部 Rerank 当前为 `candidate_disabled`，首期融合排序不得暗中调用模型重排；启用前必须用同一金标集证明 nDCG/MRR/引用正确率收益并升级检索策略版本；
- 当前正式规则、完全适用 scope 和精确 ID 有 bonus；历史、参考、候选和不完整 scope 分层过滤或降权；
- 具体权重必须通过检索评测集调优并记录版本，不能在运行时由模型修改。

### 8.7 规则冲突处理

以下任一情况返回 `RULE_CONFLICT_REQUIRES_REVIEW`，不输出唯一结论：

- 相同规则家族、适用范围和时间存在两条当前有效规则；
- V1.1 白皮书与 KEP V1.0 主表在场景定义上无法通过显式范围解释；
- 评论或用例表包含不同阈值但未批准；
- 用户未提供产品线、机型、相机入口或生效时间，导致多个规则均可能适用；
- 当前规则来源已撤回、权限变化或超过人工复核周期且未确认。

响应包含可披露的冲突项、缺失 scope、各自版本和来源定位，并创建治理待办；S3 内容只对有权限用户返回细节。

### 8.8 回答契约

知识问答返回：

```json
{
  "status": "success|insufficient_scope|conflict|not_found",
  "answer": "基于结构化规则和证据生成的简要回答",
  "ruleAtoms": [{"id": "...", "code": "...", "version": "V1.1"}],
  "formulas": [{
    "ruleAtomId": "...",
    "displayText": "权威文档中的公式展示文本",
    "source": {
      "documentId": "...",
      "documentVersion": "V1.1",
      "locator": {"section": "...", "page": null, "sheet": null, "cellRange": null},
      "quoteHash": "..."
    }
  }],
  "scope": {"scenario": "pre_capture", "effectiveAt": "..."},
  "evidence": [{
    "documentId": "...",
    "title": "...",
    "locator": {"section": "...", "sheet": null, "cellRange": null},
    "sourceUri": "authorized-uri"
  }],
  "indexVersion": "...",
  "degraded": false,
  "limitations": [],
  "traceId": "..."
}
```

`answer` 只能基于响应中同权限级别的事实生成。生成后再次验证引用存在和版本一致性。

### 8.9 公式检索、展示与应用

公式是正式规则的一部分，不能只作为计算器内部配置存在。每个可计算 RuleAtom 必须同时具备：

1. 权威来源文档和文档版本；
2. 可跳转的章节、页面或表格页签/单元格定位；
3. 与原文一致的 `formula_display_text` 和公式引用文本哈希；
4. 经过审批的 `formula_expression`、变量 Schema、单位规则、分段条件、权重、封顶/兜底和舍入规则；
5. 至少一组从权威文档或专家确认得到的计算样例，用于发布回归。

当前 V1.1 白皮书《影像基础体验打分模型白皮书 V1.1》“打分计算规则”章节提供以下权威公式，系统实现和回答必须使用该文档原文定位，不从历史 V1.0 或 PPT 拼接：

```text
Score_KEP = Σ(公共 KEI_i × 公共 KEI_i 权重) + Σ(专属 KEI_j × 专属 KEI_j 权重)
```

同章“KEI 得分计算”给出时延类线性映射示例：在示例适用区间 `100 < t <= 166 ms` 内，`y = -6.67x + 766.67`。若实验室测得 `t = 150 ms`，确定性计算器的展示过程为：

```text
y = -6.67 × 150 + 766.67 = -233.83
```

该直接代入结果与文档同时描述的“90~100 分、每 6.6ms 扣 1 分”明显不一致，因此此示例目前只能登记为 `formula_conflict_requires_review`，不能用于正式评分。这一实证说明了为什么系统必须同时保存公式原文、适用区间、计算样例和审批状态，而不能看到公式字符串就直接执行。业务确认修正公式后，新建 RuleAtom 版本并保留旧公式及冲突记录。

对于单 KEP 汇总，系统先分别计算每个公共/专属 KEI，再代入上述加权公式。例如已批准权重和 KEI 分分别为公共 `90×0.30`、专属 `80×0.70` 时：

```text
Score_KEP = 90 × 0.30 + 80 × 0.70 = 83
```

此 `83` 仅用于说明公式应用与界面展示，不代表任何具体当前 KEP 的正式权重或得分；只有权重、KEI 分和适用范围均来自已批准 RuleAtom 时，才能生成候选或复核 ScoreResult。

评分回答不得只返回最终数字。只要回答包含分数，就必须按以下顺序展示：

```text
规则版本与适用范围
  -> 公式原文/规范展示
  -> 公式来源文档与定位
  -> 本次输入变量、数值、单位和 Evidence
  -> 代入式
  -> 分段/扣分/权重等逐项计算
  -> 舍入、封顶或兜底处理
  -> 候选分或复核分
  -> 正式性状态和限制说明
```

结构化响应增加 `scoreApplications`：

```json
{
  "scoreResultId": "...",
  "resultRole": "candidate|reviewed",
  "officiality": "development_candidate|reviewed_candidate|formal",
  "ruleVersion": "V1.1",
  "scoreScope": {"type": "kep", "code": "..."},
  "items": [{
    "ruleAtomId": "...",
    "formula": {
      "displayText": "权威文档中的公式展示文本",
      "sourceDocumentId": "...",
      "sourceLocator": {"section": "...", "page": null, "sheet": null, "cellRange": null},
      "quoteHash": "..."
    },
    "inputs": [{
      "variable": "measuredValue",
      "value": "<number>",
      "unit": "<approved-unit>",
      "evidenceIds": ["..."]
    }],
    "substitutionExpression": "由确定性计算器生成的代入式",
    "steps": [{"type": "segment|deduction|weight|rounding", "result": "..."}],
    "result": {"raw": "<number>", "rounded": "<number>"}
  }],
  "limitations": []
}
```

公式原文与机器表达式不一致、原文哈希变化、来源已撤权或版本失效时，公式状态设为 `formula_unverified`，停止评分并进入知识治理。对无权阅读公式来源的用户，不得泄露公式正文或通过代入过程反推出受限阈值；系统只返回无权限提示或经批准的概括。

## 9. 知识图谱投影

### 9.1 定位

图谱是业务库和知识索引的只读投影。源事实更新后重建投影；图谱接口不提供任意关系写入。候选关系审批通过后先写业务关系，再进入下一版投影。

### 9.2 节点和关系

节点类型：`Source/Document/Section/RuleVersion/RuleAtom/Scenario/ExperiencePath/Metric/TestCase/TestRun/TestFile/Evidence/Finding/ScoreResult/Issue/JiraIssue/ComparisonStudy/ComparisonSubject/ComparisonResult/Review/Report/ReportTemplateVersion`。

正式关系：`contains/defines/applies_to/measures/maps_to/supports/generated_from/calculated_from/uses_formula/similar_to/reviewed_as/included_in/supersedes/compares/derived_from/visualized_by/links_to/rendered_with`。

每个关系保存 `source_ref`、`confidence`、`status`、`version`、`permission_scope_id`。模型提出的关系为 `candidate`；`similar_to` 和责任域关联必须人工确认后才 `published`。

### 9.3 查询 API 行为

- 必须指定 `rootType/rootId` 或搜索后选根；
- 默认深度 1，最大深度 2；
- 默认上限 200 节点/400 关系，硬上限 500/1000；
- 先在数据库应用 permission、classification、status 和 version 过滤，再计算数量和邻接；
- 被过滤节点不返回占位、名称、边数量或可推断统计；
- 返回 `indexVersion`、截断标识、下一步展开 token 和允许的详情链接；
- 路径 token 绑定用户和查询 scope，短期有效，防止越权复用。

### 9.4 前端图谱交互

- 场景总览、规则视图、TestRun 视图、问题追溯和版本演进五种预设；
- 搜索定位、按类型/关系/版本/风险/复核状态过滤；
- 单击节点打开详情侧栏；双击或显式按钮展开；
- 保留用户展开位置，跳转详情后可返回；
- 显示图例、当前筛选、节点/关系数量、索引版本和更新时间；
- 节点过多时要求收窄条件，不通过缩小字号强行展示。

## 10. 实验室数据、评分与证据工具

### 10.1 Tool 通用契约

```ts
type ToolDefinition = {
  name: string;
  version: string;
  inputSchema: JsonSchema;
  outputSchema: JsonSchema;
  requiredPermissions: string[];
  acceptedClassifications: string[];
  idempotent: boolean;
  timeoutMs: number;
  maxOutputBytes: number;
  implementation: "in_process" | "subprocess";
};
```

每次调用固定 Tool 版本，校验参数，生成 `arguments_hash` 和 `idempotency_key`。子进程只使用可执行文件绝对路径与参数数组；工作目录为该 TestRun 的沙箱目录；环境变量使用白名单；超时后终止进程树并清理临时文件。

### 10.2 首期确定性 Tool

| Tool | 输入 | 输出 | 主要错误 |
|---|---|---|---|
| `workbook_profile` | XLSX URI、哈希 | 页签、可见性、范围、表头、公式、批注和工作簿签名 | corrupt_workbook、unsupported_feature |
| `sheet_role_resolve` | 工作簿画像、映射版本、覆盖配置 | 页签角色、置信度、冲突和人工确认项 | ambiguous_role、deprecated_conflict |
| `lab_result_parse` | 有效页签、字段映射 | 原始 MeasurementResult、样本和来源定位 | schema_mismatch、merged_cell_error |
| `field_map` | 表头、mapping version | 标准字段、未知字段和缺失字段 | required_field_missing |
| `test_case_map` | TCID、KEP/KEI、用例库 | 唯一用例/指标映射和候选项 | mapping_missing、mapping_ambiguous |
| `metric_normalize` | 原值、值类型、环境 | 标准测量结构并保留原值 | invalid_value_type、parse_error |
| `unit_convert` | 值、源单位、目标单位、白名单 | 换算值、换算因子和规则版本 | unit_unknown、unit_incompatible |
| `data_quality_validate` | MeasurementResult、用例、规则和主体 | blocker/warning/info 检查结果 | sample_insufficient、environment_mismatch |
| `rule_formula_resolve` | RuleAtom、规则版本、scope | 公式展示文本、机器表达式、变量、单位、来源定位和校验状态 | formula_missing、formula_unverified、rule_conflict |
| `score_calculate` | 已验证公式、MeasurementResult、计算 profile | ScoreItem、代入式、逐项明细和 ScoreResult | variable_missing、unit_mismatch、unsupported_formula、calculation_error |
| `comparison_calculate` | 已对齐主体、指标和评分 | 差值、变化率、排名、统计和限制 | incomparable、normalization_unavailable |
| `visualization_build` | ComparisonResult | VisualizationSpec、fallback table 和 datasetHash | unsupported_chart、dataset_mismatch |
| `jira_parse` | CSV/HTML/附件目录、映射版本 | JiraIssue、评论、附件和 TCID 引用 | encoding_error、mapping_missing |
| `jira_evidence_match` | JiraIssue、TCID、MeasurementResult、附件 | 候选关联、方法和置信度 | no_candidate、permission_denied |

工具配置版本与代码版本共同进入 ToolRun，避免同一名称下结果不可复现。`media_probe/video_frame_extract/log_parse` 等媒体工具只保留在可选附件适配器注册表中，不属于首期固定工作流、里程碑退出条件或业务验收指标。

### 10.3 实验室测量语义

MeasurementResult 统一区分：

- `subject_role`：`baseline/candidate/competitor`；
- `load_profile`：`empty_load/long_decay/other`；
- `value_type`：`duration/rate/count/boolean/category/score/text`；
- `validity_status`：`valid/invalid/missing/disputed/not_applicable`；
- `mapping_status`：`mapped/unmapped/ambiguous`；
- `quality_status`：`pass/warn/block`。

实验室测试步骤中使用辅助手机、Scandog、trace 或其他工具，只记录为 `measurement_method/collection_tool`；AI 助手不复现工具测量过程，不把工具名称推导成额外测量值。

### 10.4 指标计算

系统以实验室已提供的时延、FPS、方差、丢帧、跟手性、功能结果或主观结论作为输入。每个输入必须关联源工作簿单元格或报告段落；只有附件而无实验室测量值时，默认不能计算分数。

评分公式使用受限 JSON DSL 表达，首期只支持经业务确认需要的运算类型，例如 `threshold/fixed_deduction/piecewise_linear/weighted_sum/cap_floor/rounding/grade_mapping`。不得把文档公式转换成任意 JavaScript、SQL 或模板表达式执行。

评分计算顺序固定为：

1. 根据 TestRun 冻结的规则版本、场景和 scope 解析唯一 RuleAtom；
2. 校验公式原文哈希、机器表达式、来源定位和发布状态；
3. 读取指标及其 Evidence，按白名单执行单位换算；
4. 使用十进制定点语义计算每个公式步骤，保存中间值；
5. 按规则明确的顺序应用分段、扣分、权重、封顶/兜底、舍入和等级映射；
6. 生成公式展示、输入变量、代入式、逐项结果和最终 ScoreResult；
7. 使用同一输入进行一次复算并校验结果哈希；
8. 任一步骤不确定则返回 `score_unavailable`，不得给出推测分数。

若文档只描述自然语言但没有可唯一执行的公式，系统可以展示原文和缺口，不能由 Agent 自行补出公式。自然语言到 DSL 的转换只能生成候选 RuleAtom，经业务专家审批和计算样例回归后发布。

### 10.5 MeasurementResult 到 Evidence

MeasurementResult 经以下校验后才能成为可评分证据：

- 来源文件哈希、页签/单元格或报告页定位有效；
- 原始值、显示值、公式和值类型之间没有未解释冲突；
- 解析器、字段映射和质量检查版本完整；
- 与当前 TestRun、场景和权限一致；
- 重复 TCID/指标记录已合并、分组或显式标记冲突；
- 页签不是 `deprecated/ignored/candidate`，或 candidate 已经人工批准转换角色。

Agent 可以组合、命名和解释 Evidence，不能修改原始测量值、单位、来源定位或哈希。任何修正必须通过 Review 创建新的复核输入和 ScoreResult。

## 11. Agent Harness 详细设计

### 11.1 运行快照

WorkflowRun 创建时固化：

- `workflowId/version/contentHash`；
- Agent ID/version；
- Skill ID/version/contentHash；
- Model provider/model/version/关键参数；
- Tool 名称/version/配置 profile；
- 规则版本和 `indexVersion`；
- 输出 Schema 版本；
- 预算、重试和人工复核策略。

快照存 `snapshot_json/hash`。运行中定义变化只影响新任务。

### 11.2 AgentRunner 循环

```text
load snapshot and authorized context
  -> create agent_run
  -> send model request
  -> validate requested tool and arguments
  -> execute tool with timeout and idempotency
  -> redact/crop result and append context
  -> repeat within budget
  -> validate final structured output
  -> validate evidence/rule/permission references
  -> persist immutable output
```

默认限制：最多 8 个工具步骤；相同工具和相同参数连续失败 2 次阻断；模型瞬时错误最多 3 次指数退避；总时长、输入/输出 Token、单工具超时和输出字节均配置化。任何上限触发都返回明确状态和 limitation。

### 11.3 模型网关

`ModelGateway` 统一：

- 企业批准 provider、调用通道（`official_direct/authorized_cloud/third_party_relay`）、模型别名和有序候选池；
- messages/tool schemas/structured output 适配；
- 超时、限流、可重试错误和不可重试错误语义；
- Token、费用、请求耗时和模型响应 ID；
- 敏感内容策略、日志脱敏和原始响应受控存储；
- 测试用 FakeModel 和离线回放模式。

业务代码不得直接调用模型 SDK。Provider API key 只从 Credential Provider 读取。

对话页面回答建立以下业务优先候选池：

| 顺序 | 目标模型 | 计划通道 | 状态与约束 |
|---|---|---|---|
| 1 | OpenAI `gpt-5.6`（官方别名，上游路由到 `gpt-5.6-sol`） | 预计以第三方中转站为主；官方直连可获得时优先直连 | `candidate_restricted`；中转站只允许脱敏 POC，S2/S3 默认跳过 |
| 2 | DeepSeek `deepseek-v4-pro` | DeepSeek 官方 API 直连优先 | 第一生产可行候选；仍需 Region、保留/训练政策和安全审批 |
| 3 | 阿里云百炼通义千问高准确率稳定版 | 阿里云官方 API | 同 Region/企业治理备选；模型 ID 经控制台和 POC 冻结 |
| 后续 | Claude、Gemini、豆包等 | 对应官方或企业批准渠道 | `candidate_disabled`；首期不申请 |

首期只从前三项中申请两家。推荐生产优先组合为 DeepSeek + 通义千问；如需优先比较最高质量，可选择 GPT-5.6 中转 + DeepSeek，但 GPT-5.6 中转在批准前只处理脱敏材料。候选顺序只表达质量/业务偏好，不覆盖数据安全：实际路由顺序为“密级允许 -> 通道已批准 -> 模型健康 -> 业务优先级”。`third_party_relay` 不得因排在第一而绕过密级门禁；未取得书面批准时，S2/S3 请求直接跳到下一家可用的官方/批准通道。不同 Provider 间的自动降级必须记录原 Provider、目标 Provider、原因、模型 profile 和回答差异风险，不能在一次已开始的 AgentRun 中静默更换模型。

GPT-5.6 中转站不能仅凭响应中的 `model` 字段证明真实上游。启用前必须取得中转运营主体、上游授权/采购关系、数据处理协议、传输与存储 Region、不训练/保留/删除政策、子处理方、SLA、限流、审计和事故通知；使用独立中转凭据、域名白名单和 TLS，禁止转发原始 S2/S3 文档。项目保存 `channel_type/relay_vendor/declared_upstream_model/provider_response_model/model_profile_version/request_id`，并通过固定金标、延迟/Token 特征和输出漂移监控发现疑似换模；这些检测只能发现异常，不能替代上游真实性合同证明。

所有候选都必须支持或适配长上下文、结构化 JSON、Tool Calling、流式输出、请求 ID 和企业配额。实际 `provider/model_id/api_version/region/channel_type` 在账号可见能力和金标 POC 后写入版本化 Model Profile。模型只负责组织回答、解释和候选结论，规则查询、评分、权限和发布仍由确定性服务控制。未完成 O-06 门禁时，生产 Profile 拒绝启用真实模型，开发使用 FakeModel 或脱敏回放。

### 11.4 ToolRegistry

Tool 注册时验证名称唯一、语义版本、Schema 可编译、超时和权限声明。Agent 只看到该快照白名单中的 Tool；隐藏 Tool 不能通过 prompt 名称调用。

Tool 输出进入模型上下文前执行：

1. JSON Schema 验证；
2. 权限和密级验证；
3. 敏感字段脱敏；
4. 大结果按证据引用裁剪；
5. 保存完整结果到受控存储并返回引用。

### 11.5 SkillRegistry

每个 Skill 目录至少包含：

```text
skills/<skill-id>/<version>/
  SKILL.md
  manifest.json
  input.schema.json
  output.schema.json
  fixtures/
```

`manifest.json` 包含 `skillId/version/scenarios/allowedTools/ruleBaseline/reviewPolicy/contentHash`。Skill 不能包含可执行脚本路径、密钥、自动发布指令或自修改流程。修改必须升版本并运行金标回归。

### 11.6 首期 Agent/Skill

| Agent | Skill | 允许 Tool | 禁止事项 |
|---|---|---|---|
| Evidence Agent | `pre-capture-evidence` / `capture-evidence` | media/log/metric/timeline/evidence 只读工具 | 不引用无来源事实，不改测量值 |
| KEI Explain Agent | `kei-rule-explain` | knowledge search/explain、rule/formula lookup | 只解释公式、变量和来源，不执行数值计算，不选择冲突规则 |
| History Agent | `history-issue-analysis` | history search、graph read | 相似关系只作为候选 |
| Comparison Insight Agent | `comparison-insight-draft` | ComparisonResult/Comparability/Jira/Evidence 只读 | 不计算差值和排名，不把不可比数据写成优劣结论 |
| Jira Issue Agent | `jira-issue-analysis` | JiraIssue/comment/attachment、history search、evidence candidate | 只提出候选关联，不自动确认 IssueEvidenceLink |
| Report Agent | `experience-report-draft` | validated facts/ScoreResult/ComparisonResult read、template render | 不重算或修改分数，不直接查原始全库，不批准/发布 |
| Insight Agent | 后续受控 Skill | gold/review aggregate read | 不修改规则，不在首期主链自动运行 |

`calculate_candidate_score` 和 `finalize_reviewed_score` 是确定性工作流节点，不是 Agent。KEI Explain Agent 可以返回所需 RuleAtom 和公式引用，但评分节点必须重新从业务库读取并校验公式，不能直接信任模型转述的公式文本。

### 11.7 Agent 输出契约

```json
{
  "schemaVersion": "1.0",
  "runId": "agent-run-id",
  "status": "success",
  "conclusion": "候选结论",
  "findings": [{
    "type": "response_delay",
    "title": "候选问题标题",
    "severity": "major",
    "evidenceIds": ["evidence-id"],
    "ruleReferences": [{"ruleAtomId": "rule-id", "version": "V1.1"}],
    "confidence": 0.86,
    "riskLevel": "medium",
    "limitations": []
  }],
  "formulaReferences": [{
    "ruleAtomId": "rule-id",
    "sourceDocumentId": "document-id",
    "sourceLocator": {"section": "...", "page": null, "sheet": null, "cellRange": null}
  }],
  "scoreResultRefs": ["score-result-id"],
  "needsHumanReview": true,
  "limitations": []
}
```

输出验证顺序：JSON parse、Schema、枚举和值域、Evidence 存在和权限、Rule 版本与适用范围、公式来源存在、ScoreResult 存在且哈希有效、结论-引用最小完整性、风险-复核策略。Agent 输出中的分数文本不得成为事实；报告只读取评分节点生成的 ScoreResult。不得用正则或字符串拼补非法 JSON 后继续业务流程；允许在同一 AgentRun 内进行一次“仅修复格式”的受控重试，仍失败则转人工。

### 11.8 上下文组成

Agent 上下文只包含完成当前节点所需内容：

- 系统约束和 Skill；
- Workflow/TestRun 最小元数据；
- 已授权、已校验的上游结构化结果；
- 检索返回的有限证据和引用；
- Tool Schema；
- 输出 Schema。

不包含其他用户数据、全量 S3 文档、密钥、内部路径、历史 prompt 或模型思维过程。上下文裁剪优先保留规则 scope、证据定位和 limitation。

### 11.9 事件与取消

事件序列至少包括：`agent_started/model_request_started/model_request_completed/tool_execution_started/tool_execution_progress/tool_execution_completed/agent_step_completed/output_validation_started/output_validation_failed|completed/agent_completed|failed|cancelled`。

事件只追加，按 `sequence_no` 有序。用户取消后不再发起新模型或 Tool 调用；正在执行的可中止工具结束后写 cancelled。已经产生的 MeasurementResult、质量检查和审计保留，但不自动进入报告。

### 11.10 平台运行时移植与隔离

FastGPT 参考实现只作为平台层行为来源，不作为运行时服务依赖。Python 重实现时按以下顺序处理：

1. 先记录源 commit 和文件范围，抽取纯运行时算法，去除 FastGPT UI、产品配置、MongoDB Model、计费、Team/Tmb 和商业节点依赖；
2. 使用本项目 Pydantic `contracts` 重写输入/输出边界，所有 Tool 调用经过 `ToolRegistry`、权限和密级校验；
3. 使用 PostgreSQL 持久化 WorkflowRun、AgentRun、ToolRun 和事件摘要，Redis 只做唤醒、缓存和短期协调；
4. 使用本项目 `EventSink`、`requestId`、`correlationId` 和 OpenTelemetry 适配运行事件，不直接复用 FastGPT 前端协议；
5. 每次移植保留源 commit、变更范围、许可证、测试差异和回退方案；升级移植模块必须通过契约、状态机、权限和金标回归。

Python 重实现的平台运行时不得直接生成正式 `ScoreResult`、批准 `Finding`、发布 `Report` 或修改 `RuleAtom`。这些动作只能由本项目确定性服务和业务状态机执行。

## 12. API 与事件契约

### 12.1 通用约定

- 基础路径 `/api/v1`，JSON 使用 camelCase；数据库使用 snake_case。
- ID 为字符串；时间为带时区的 ISO 8601；时长统一以 `Ms` 后缀表示。
- 列表使用 cursor 分页：`items/nextCursor/hasMore`；禁止无上限列表。
- 命令类 POST 支持 `Idempotency-Key`；上传完成和飞书回调必须提供。
- 每个响应包含 `requestId`；异步任务返回 `202`、资源 ID 和状态地址。
- OpenAPI 由 FastAPI/Pydantic 运行时模型生成；`contracts` Python 包是请求、响应和事件的事实源，不手写第二套 DTO。前端 TypeScript 客户端从发布的 OpenAPI 文档生成，不维护独立业务 DTO。
- 资源权限不足统一返回 404 或最小 403，按安全策略避免暴露资源是否存在。

错误结构：

```json
{
  "error": {
    "code": "RULE_CONFLICT_REQUIRES_REVIEW",
    "message": "无法确定唯一当前规则",
    "details": {"missingScopes": ["deviceModel"]},
    "retryable": false,
    "requestId": "request-id"
  }
}
```

`message` 面向用户，不包含栈、SQL、内部路径、provider 原始错误或密钥。详细错误写受控日志。

### 12.2 身份与系统

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/me` | 当前用户、角色、scope 和功能开关 |
| GET | `/health/live` | 进程存活，不访问外部服务 |
| GET | `/health/ready` | 数据库、当前索引、存储和关键配置就绪 |
| GET | `/system/status` | 知识版本、队列、飞书、模型降级和构建状态，按角色裁剪 |

### 12.3 对话

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/conversations` | 创建 Web 会话 |
| GET | `/conversations` | 按更新时间分页读取当前用户可见会话 |
| GET | `/conversations/{id}` | 会话标题、状态和关联业务对象摘要 |
| PATCH | `/conversations/{id}` | 重命名或归档，带 rowVersion |
| GET | `/conversations/{id}/messages` | cursor 分页读取已权限裁剪的消息 |
| POST | `/conversations/{id}/messages` | 提交用户消息、附件引用和显式命令，异步返回 202 |
| GET | `/conversations/{id}/events` | SSE 返回消息增量和公开业务运行事件，支持 `Last-Event-ID` |

对话消息请求可以引用已完成的 uploadId、TestRun 或 WorkflowRun，但不得直接携带自定义 Tool、公式、权限 scope 或发布命令。服务端完成意图识别后调用现有知识、TestRun、Workflow、Review 和 Report API；对话层不复制这些业务逻辑。助手消息只持久化经 Schema、引用和权限校验后的内容。

### 12.4 TestRun 与文件

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/test-runs` | 创建 draft TestRun |
| GET | `/test-runs` | 按项目、场景、构建、状态筛选 |
| GET | `/test-runs/{id}` | 详情和数据完整性 |
| PATCH | `/test-runs/{id}` | 仅 draft/invalid 可改字段，带 rowVersion |
| POST | `/uploads` | 创建上传会话，返回受控 uploadId |
| PUT | `/uploads/{id}/parts/{partNo}` | 分片上传；首期小文件可简化为单片 |
| POST | `/uploads/{id}/complete` | 校验哈希并绑定 TestRun/候选知识 |
| POST | `/test-runs/{id}:validate` | 异步校验实验室结果包 |
| POST | `/test-runs/{id}:create-revision` | 冻结字段变更时创建 revision |
| GET | `/test-runs/{id}/lab-package` | 结果包、文件、页签画像和映射版本 |
| GET | `/test-runs/{id}/sheet-profiles` | 页签角色、状态、置信度、公式/批注统计 |
| POST | `/test-runs/{id}/sheet-profiles:confirm` | 批量确认页签角色；废弃转有效需高权限和原因 |
| GET | `/test-runs/{id}/measurements` | 按 TCID、KEP/KEI、主体、环境和质量状态查询测量值 |
| GET | `/measurements/{id}` | 原始/标准值、样本、来源单元格、映射和质量检查 |
| GET | `/test-runs/{id}/data-quality` | blocker/warning/info 清单和处理状态 |

上传接口不接受客户端提供的最终存储路径；服务端生成 URI。下载通过授权 API 或短期签名受控链接，不暴露本地绝对路径。

### 12.5 Workflow、Measurement、Evidence 和 Finding

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/test-runs/{id}/workflow-runs` | 创建分析工作流，返回 202 |
| GET | `/workflow-runs/{id}` | 状态、进度、快照摘要和错误 |
| GET | `/workflow-runs/{id}/events` | SSE；支持 `Last-Event-ID` |
| POST | `/workflow-runs/{id}:cancel` | 请求取消 |
| POST | `/workflow-runs/{id}:retry` | 对允许失败节点重试，管理员/操作人受限 |
| GET | `/evidences/{id}` | 实验室单元格/报告/Jira/可选附件证据详情 |
| GET | `/workflow-runs/{id}/findings` | Finding 清单 |
| GET | `/findings/{id}` | Finding、证据、规则和复核历史 |
| GET | `/workflow-runs/{id}/score-results` | 候选分、复核分、不可计算原因和版本链 |
| GET | `/score-results/{id}` | 公式来源、变量、Evidence、代入式、逐项计算和结果 |
| POST | `/workflow-runs/{id}:recalculate-score` | 使用已持久化的复核输入重新计算，不接受客户端自定义公式 |

SSE 事件只有业务状态、步骤、进度、已解析测量值/质量阻断/证据数量、耗时和错误摘要，不发送模型内部推理或原始受限内容。

### 12.6 Review 与 Report

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/findings/{id}/reviews` | 接受、修正、驳回、数据不足 |
| POST | `/reviews/{id}:arbitrate` | 仲裁分歧 |
| GET | `/review-queue` | 按场景、风险、状态和负责人查询 |
| GET | `/reports/{id}` | 报告状态和当前版本 |
| GET | `/reports/{id}/versions/{version}` | 不可变报告事实和渲染链接 |
| POST | `/reports/{id}:submit-review` | 草稿提交报告级复核 |
| POST | `/reports/{id}:return` | 退回修改 |
| POST | `/reports/{id}:approve` | 批准指定版本 |
| POST | `/reports/{id}:publish` | 发布到已配置目标，返回 202 |
| POST | `/reports/{id}:revoke` | 撤销发布 |

所有命令请求包含 `rowVersion` 和 `reason`（需要时）。发布接口不允许临时传任意 URL/目录，只接受管理员预配置的 `publicationTargetId`。

#### 12.6.1 Comparison、Jira 与报告模板

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/comparison-studies` | 创建 draft 对比任务并指定类型和范围 |
| GET | `/comparison-studies` | 按类型、项目、产品、版本、状态查询 |
| GET | `/comparison-studies/{id}` | 主体、TestRun、规则策略、可比性和当前结果 |
| PATCH | `/comparison-studies/{id}` | 仅 draft/invalid 可修改，带 rowVersion |
| POST | `/comparison-studies/{id}:validate` | 执行主体和数据可比性预检 |
| POST | `/comparison-studies/{id}/runs` | 创建 ComparisonRun，返回 202 |
| GET | `/comparison-runs/{id}` | 状态、节点、快照、限制和错误 |
| GET | `/comparison-runs/{id}/events` | SSE 返回公开业务进度 |
| GET | `/comparison-runs/{id}/results` | 对比结果、精确值、差值、排名和来源引用 |
| GET | `/comparison-runs/{id}/visualizations` | 声明式图表和 fallback table |
| POST | `/comparison-runs/{id}/reviews` | 确认可比性、原因候选和问题关联 |
| POST | `/jira-import-batches` | 登记受控 Jira CSV/XLSX 与附件导入批次 |
| POST | `/jira-import-batches/{id}:validate` | 校验字段映射、哈希、重复和权限 |
| POST | `/jira-import-batches/{id}:import` | 标准化写入 JiraIssue，返回 202 |
| GET | `/jira-issues` | 按编号、项目、版本、状态、场景和组件查询 |
| GET | `/jira-issues/{id}` | 问题正文、评论、附件和已授权 Evidence 关联 |
| POST | `/jira-issues/{id}/evidence-links` | 创建 manual 或候选关联 |
| POST | `/issue-evidence-links/{id}:review` | 确认或拒绝候选关系 |
| POST | `/report-templates` | 登记业务模板元数据和来源文件 |
| POST | `/report-templates/{id}/versions` | 创建不可变模板版本与映射 |
| POST | `/report-template-versions/{id}:distill` | 从只读 HTML 参考报告生成安全模板候选、slot 清单和差异报告 |
| POST | `/report-template-versions/{id}:validate` | 使用样例 facts 校验占位符和渲染结果 |
| GET | `/report-template-versions/{id}/mapping` | 查看章节、slot、事实来源、未映射硬编码和依赖清单 |
| POST | `/reports/{id}:render` | 使用指定已批准模板版本渲染；未指定时仅允许开发模板 |

Comparison/Jira/模板 API 沿用 permission scope、classification、rowVersion、审计和幂等约束。对话层只能调用这些业务 API，不在模型上下文中拼接数据库查询或模板文件。

### 12.7 知识与图谱

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/knowledge/search` | 权限过滤后的结构化检索 |
| POST | `/knowledge/explain` | 返回计划和 trace，限调试/管理员 |
| GET | `/rules/{id}/formula` | 返回当前用户有权查看的公式、来源定位、变量、单位和校验状态 |
| GET | `/knowledge/status` | 当前 indexVersion、陈旧和降级状态 |
| POST | `/knowledge/candidates` | 登记本地导入、用户上传或可选 API 同步候选 |
| GET | `/knowledge/candidates` | 审批队列 |
| POST | `/knowledge/candidates/{id}:approve` | 批准进入发布批次 |
| POST | `/knowledge/candidates/{id}:return` | 退回补充 |
| POST | `/knowledge/candidates/{id}:reject` | 拒绝 |
| POST | `/knowledge/releases` | 创建构建任务，仅知识管理员 |
| POST | `/knowledge/releases/{id}:rollback` | 回退到上一成功版本，仅管理员 |
| POST | `/graph/search` | 搜索可访问节点 |
| POST | `/graph/query` | 按根、深度、类型和关系查询 |

生产 MCP 只读工具调用 `/knowledge/search/status/explain` 和必要领域只读 API。`build/publish/rollback` 不向分析 Agent 暴露。

### 12.8 飞书内部回调 API

Feishu Channel 与 Business API 使用服务身份和最小 scope：

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/internal/channels/feishu/messages` | 已验证和标准化的消息命令 |
| POST | `/internal/channels/feishu/files` | 资源登记和上传会话创建 |
| POST | `/internal/channels/feishu/actions` | 卡片操作命令 |
| POST | `/internal/channels/feishu/recalls` | 消息撤回产生的取消请求 |
| GET | `/internal/channels/feishu/workflows/{id}/card-view` | 获取最小权限进度视图 |

内部 API 仍按绑定用户执行资源鉴权；服务身份不能代替最终用户扩大权限。

### 12.9 领域事件

事件 envelope：

```json
{
  "eventId": "uuid-v7",
  "eventType": "workflow.run.state_changed",
  "schemaVersion": "1.0",
  "aggregateType": "WorkflowRun",
  "aggregateId": "...",
  "occurredAt": "2026-07-28T00:00:00Z",
  "actor": {"type": "user|system|agent", "id": "..."},
  "correlationId": "request-or-workflow-id",
  "causationId": "command-or-event-id",
  "payload": {}
}
```

首期关键事件：`knowledge.candidate.submitted/approved`、`knowledge.release.published/failed`、`test_run.ready`、`workflow.run.started/progress/review_required/completed/failed/cancelled`、`finding.reviewed`、`report.approved/published/revoked`、`channel.message.denied/processed`。

事件 Schema 变更遵循向后兼容；新增可选字段不升 major，删除/改语义必须升版本并保留消费者兼容期。

### 12.10 错误码

| 类别 | 错误码示例 | HTTP/处理 |
|---|---|---|
| 输入 | `VALIDATION_FAILED`、`UNSUPPORTED_FILE_TYPE`、`HASH_MISMATCH` | 400/422，不重试 |
| 身份权限 | `UNAUTHENTICATED`、`FORBIDDEN`、`RESOURCE_SCOPE_DENIED` | 401/403/404 |
| 状态 | `INVALID_STATE_TRANSITION`、`VERSION_CONFLICT`、`IDEMPOTENCY_CONFLICT` | 409 |
| 知识 | `KNOWLEDGE_INDEX_UNAVAILABLE`、`RULE_CONFLICT_REQUIRES_REVIEW`、`SOURCE_STALE`、`FORMULA_UNVERIFIED` | 409/503/返回受限结果 |
| 评分 | `SCORE_UNAVAILABLE`、`VARIABLE_MISSING`、`UNIT_MISMATCH`、`UNSUPPORTED_FORMULA`、`SCORE_RECOMPUTE_MISMATCH` | 不猜测分数；修正规则/输入后重新计算 |
| 工具 | `TOOL_TIMEOUT`、`TOOL_SCHEMA_MISMATCH`、`UNKNOWN_LOG_FORMAT` | 按 retryable 重试或转人工 |
| Agent | `MODEL_TIMEOUT`、`MODEL_RATE_LIMITED`、`AGENT_BUDGET_EXCEEDED`、`OUTPUT_VALIDATION_FAILED` | 重试上限后失败/数据不足 |
| 外部 | `FEISHU_API_UNAVAILABLE`、`STORAGE_UNAVAILABLE`、`CHUNKING_PROVIDER_UNAVAILABLE`、`CHUNKING_OUTPUT_INVALID`、`PUBLICATION_FAILED` | 502/503，幂等重试；无效分块输出进入隔离区 |
| 系统 | `INTERNAL_ERROR`、`DATABASE_BUSY` | 500/503，告警 |

## 13. Web 前端详细设计

### 13.1 设计定位与参考风格

Web 端采用“深色\浅色 AI 控制台 + 对话驱动工作流”的整体形态。参考界面的可借鉴特征包括：固定左侧分组导航、窄顶部工具栏、深色中性背景、单一高识别度强调色、对话中的可折叠运行记录、底部固定输入区，以及知识文档与知识图谱的双视图切换。

本项目不复制参考产品的品牌、个人记忆、通用技能和开发工具概念，而是将同一视觉语言映射为影像体验评测业务：

- 首屏从“工作台”调整为“对话”；
- 对话可以查询规则、提交测试材料、创建分析任务、查看进度、解释公式与分数、进入复核和获取报告；
- 测试、复核、报告、知识和治理仍保留专业页面，复杂操作不挤进对话气泡；
- 运行记录只展示业务节点、工具名称、状态、耗时和产物，不展示模型思维过程、系统提示词或密钥；
- 所有 AI 结论继续受状态机、权限、Evidence、RuleAtom、ScoreResult 和人工复核约束。

产品显示名暂定为“影像体验 AI”，副标题为“评测控制台”，通过部署配置修改，不写死在组件中。

### 13.2 视觉系统

#### 13.2.1 色彩令牌

默认使用深色主题，页面不得做成单一绿色界面。绿色只承担品牌、选中和成功语义，证据、待处理、风险和错误使用独立色彩：

| Token | 建议值 | 用途 |
|---|---|---|
| `bg.app` | `#0C0E10` | 应用主背景 |
| `bg.sidebar` | `#090A0B` | 左侧导航 |
| `bg.topbar` | `#17191B` | 顶部工具栏 |
| `bg.surface` | `#171A1D` | 对话响应、文档和工具面板 |
| `bg.surfaceRaised` | `#1D2023` | 当前导航、输入区、浮层 |
| `border.default` | `#2C3136` | 面板、表格和分隔线 |
| `text.primary` | `#F1F3F5` | 主文字 |
| `text.secondary` | `#9AA5B3` | 次要信息、时间和路径 |
| `accent.primary` | `#4CCB7F` | 品牌、当前项、发送和成功 |
| `accent.evidence` | `#5B9BD5` | Evidence、引用和可跳转定位 |
| `status.pending` | `#E7B34D` | 等待、规则冲突和需复核 |
| `status.danger` | `#E05D5D` | 失败、高风险和阻断 |
| `status.neutral` | `#7F8A98` | 跳过、归档和不可用 |

文本、图标和边框必须满足可读性要求。颜色不作为唯一状态信号，所有状态同时显示图标和文字。

#### 13.2.2 尺寸与形状

- 桌面左侧导航展开宽度 `232px`，收起宽度 `64px`；
- 顶部工具栏高度 `56px`；
- 对话输入区最小高度 `64px`，附件或多行输入时向上扩展，最大高度 `180px`；
- 主内容区最小宽度 `0`，避免 Flex 子项造成横向溢出；
- 内容最大阅读宽度：对话 `1280px`，文档正文 `1120px`，表格和图谱可使用全部可用宽度；
- 常规间距使用 `4/8/12/16/24/32px`；
- 面板、输入框、菜单和按钮圆角不超过 `8px`；
- 图标按钮固定为 `36x36px` 或 `40x40px`，不会因文字、loading 或 tooltip 改变布局；
- 不使用渐变、发光球、装饰性背景图和大面积彩色卡片。

#### 13.2.3 字体与图标

- 中文界面使用系统无衬线字体栈，代码、公式变量、ID 和日志使用等宽字体；
- 正文 `14px`，紧凑辅助文字 `12px`，页面标题 `24px`，面板标题 `16px`；字号不随视口宽度缩放；
- 字间距统一为 `0`；
- 使用 Lucide React 图标，不手绘 SVG；
- 熟悉的命令使用图标按钮，例如新建、上传、发送、展开、刷新、复制、定位和下载；不熟悉的图标必须有 tooltip 和可访问标签。

### 13.3 应用壳层与导航

#### 13.3.1 左侧导航

左侧导航按业务域分组，首项和默认路由为“对话”：

```text
影像体验 AI
评测控制台

智能助手
  对话

评测
  测试任务
  复核队列
  报告

知识
  知识库
  知识图谱

治理（按权限显示）
  知识治理
  系统配置

监控（按权限显示）
  运行日志
  系统状态

底部：环境 / 服务状态 / 版本
```

- 分组可以折叠，但当前路由所属分组始终展开；
- 当前项使用深灰底、左侧强调线、强调色图标和白色文字；
- 导航收起后只显示图标，hover/focus 显示 tooltip；
- 最近对话不长期占用主导航，可通过对话页顶部的历史按钮打开抽屉；
- 无权限的治理和监控项不返回名称和数量，不能只做视觉隐藏后仍允许路由访问。

#### 13.3.2 顶部工具栏

顶部左侧显示面包屑和当前对象，例如“对话 / 当前会话”或“测试任务 / TR-...”。右侧依次放置：

- 当前知识版本与降级状态；
- 通知；
- 帮助/文档；
- 主题设置；
- 当前用户菜单。

首期语言默认为中文；只有实际完成多语言时才显示语言切换。不得保留无业务意义的首页、GitHub 或装饰图标。

### 13.4 首屏：对话页面

#### 13.4.1 页面目标

用户登录后直接进入 `/chat`。对话是所有常用能力的统一起点，不需要先理解 TestRun、WorkflowRun、RuleAtom 等内部对象。用户可以用自然语言发起任务，但后端仍通过明确意图、权限、Schema 和业务 API 执行。

空会话不展示产品功能说明或营销文案。中心区域只显示产品名、简短问题“今天要评测什么？”以及三个明确命令：

- `分析测试包`；
- `查询体验规则`；
- `查看待复核`。

这些命令直接进入对应输入或页面，不展示教程式说明。

#### 13.4.2 桌面布局

```text
┌──────────────┬─────────────────────────────────────────────────────┐
│ 左侧导航      │ 面包屑                         状态 / 通知 / 用户   │
│              ├─────────────────────────────────────────────────────┤
│ 对话          │                                                     │
│ 测试任务      │  用户消息                                           │
│ 复核队列      │                                                     │
│ 报告          │  助手响应                                           │
│ 知识库        │  ├─ 运行记录（可折叠）                              │
│ 知识图谱      │  ├─ 结论 / 证据 / 规则 / 公式与评分                 │
│ ...          │  └─ 打开任务 / 进入复核 / 查看报告                   │
│              │                                                     │
│ 环境与版本    ├─────────────────────────────────────────────────────┤
│              │  添加 / 上传   输入消息或 / 命令          发送       │
└──────────────┴─────────────────────────────────────────────────────┘
```

消息区独立滚动，顶部工具栏和底部输入区固定在应用壳层内。底部输入区占据自己的布局空间，不覆盖最后一条消息。

#### 13.4.3 用户消息

- 用户消息右对齐，使用强调色实心背景、深色文字和最大宽度 `72%`；
- 长链接、文件名和中文长词允许换行，不溢出容器；
- 消息下方显示发送时间和状态；
- 附件以紧凑文件行显示类型图标、文件名、大小、上传/校验状态和移除按钮；
- 用户提交后不允许在前端静默修改原消息；需要更正时发送补充消息或进入 TestRun 修订流程。

#### 13.4.4 助手响应

助手响应左对齐，头像和主体分列。简单回答使用无边框正文；包含工具运行、证据、评分或业务动作时使用一个扁平的响应面板，不在面板中继续嵌套装饰卡片。

响应按内容需要组合以下区域：

1. 运行记录；
2. 结论摘要；
3. Evidence；
4. 规则、公式和适用范围；
5. 候选分或复核分及公式代入；
6. limitation、冲突或数据不足；
7. 后续命令。

结构化结果使用分隔线、标题、表格和可展开详情，不使用连续的彩色卡片。来源、Evidence、规则 ID、公式定位和 TestRun/WorkflowRun ID 都是可跳转链接，但跳转前仍由服务端鉴权。

#### 13.4.5 运行记录

参考界面中逐项工具调用的表达方式，但名称改为用户可理解的业务步骤。默认只展开当前步骤和失败步骤，完成步骤折叠为一行：

```text
输入校验                  已完成  0.2s
工作簿与页签识别          已完成  8 个页签
字段与用例映射            已完成  116 条测量值
数据质量校验              已完成  2 个 warning
规则与公式匹配            已完成  V1.1
候选分计算                已完成  88 / 候选分
人工复核                  等待中
```

展开后只展示：节点名称、Tool/Agent 公开名称、状态、开始/结束时间、耗时、输入/输出对象引用、错误摘要和重试记录。不得展示模型思维过程、隐藏 prompt、完整上下文、密钥或原始 provider 响应。

#### 13.4.6 规则、公式与评分响应

对话中只要给出数值分数，必须在同一响应中提供可展开的计算依据：

- 规则版本、KEI/KEP 和适用范围；
- 公式展示文本；
- 权威文档和章节/页面/页签单元格定位；
- 本次变量、单位和 Evidence；
- 代入式、分段/扣分/权重步骤、舍入和结果；
- `系统候选分/人工复核分/正式分` 文字标签；
- limitation 和权限说明。

摘要可以只展示最终分和关键扣分项，但公式与完整代入过程必须在同一响应的展开区域中存在，不能只提供“查看详情”后跳到另一个无上下文页面。

#### 13.4.7 对话输入区

输入区固定在页面底部，组成如下：

- 新建会话图标；
- 添加/上传图标；
- 自动增长的多行输入框；
- 发送图标按钮；
- 上传或长任务进行中时的状态与取消按钮。

输入框支持 `/` 命令，首期固定为：`/analyze`、`/rule`、`/progress`、`/review`、`/report`。命令选择器显示命令名称和简短动作，不暴露内部 Tool 名称。Enter 发送，Shift+Enter 换行；输入法组合期间不得误发送。

拖入文件或点击上传后先进入附件区。若用户请求分析但缺少项目、设备、构建、场景或 TestRun 绑定，对话内弹出结构化信息抽屉补齐，不通过多轮自然语言猜字段。

#### 13.4.8 对话支持的首期业务流

| 用户意图 | 对话行为 | 深度操作入口 |
|---|---|---|
| 查询规则、公式或历史问题 | 返回带版本、范围和来源的答案 | 打开知识文档或图谱节点 |
| 导入实验室结果包 | 校验工作簿/报告并收集 TestRun 元数据 | 打开新建 TestRun 抽屉 |
| 创建分析任务 | 创建 WorkflowRun 并内联更新进度 | 打开 TestRun/Workflow 详情 |
| 查询进度 | 返回当前节点、耗时、测量值/阻断项数量和失败原因 | 打开运行审计 |
| 查看候选问题和分数 | 返回摘要、MeasurementResult、Evidence、公式和代入过程 | 打开实验室数据和规则评分页 |
| 处理复核 | 低风险简单动作可从卡片发起；修正必须进入工作台 | 打开复核工作台 |
| 查看报告 | 返回状态、版本和摘要 | 打开报告预览 |

对话不得直接批准知识、发布报告、修改规则、选择冲突规则或绕过人工复核。高权限动作只能跳转到对应专业页面完成。

#### 13.4.9 会话历史

- 顶部历史按钮打开右侧抽屉，按今天、最近 7 天和更早分组；
- 会话标题由首条有效用户意图生成，允许用户重命名；
- 每条会话显示最后更新时间、关联 TestRun/WorkflowRun 和运行状态；
- 删除操作实际进入受控归档或按保留策略删除，不影响已创建的 TestRun、Review、ScoreResult 和 Report；
- 会话切换恢复消息、展开状态和滚动位置，不把受限正文长期缓存在浏览器。

#### 13.4.10 对比分析、Jira 与报告模板交互

对话首屏增加三个业务命令入口：`版本对比`、`竞品对比`、`分析 Jira`。用户可以自然语言提问，例如“对比当前版本、上个版本和某竞品在拍前体验上的变化”，系统在对话内打开结构化范围确认抽屉，明确基准主体、候选/竞品、场景、TestRun、指标范围和规则归一化策略。

对比回答按以下顺序展示：

1. 结论摘要和可比性状态；
2. 主图表；
3. 精确值对比表；
4. 主要提升、退化和竞品差距；
5. 公式、规则版本、变量和代入过程；
6. Evidence 与 Jira 问题单；
7. limitation 和生成报告命令。

图表使用固定高度和响应式宽度，不因图例、加载或空状态改变消息布局。版本趋势使用折线图或斜率图，竞品对比使用分组柱状图，多 KEI 使用热力图，扣分构成使用瀑布图。每个数据点提供键盘可访问的 tooltip，并可跳转到 ComparisonResult、ScoreResult、Evidence 或 JiraIssue。颜色不是唯一差异编码；图表必须同时有数值标签或精确值表。

前端只渲染服务端返回的 VisualizationSpec 白名单字段，不执行任意 formatter、函数、HTML 或模型生成脚本。图表与表格显示同一 `datasetHash`；哈希或数据行数不一致时显示错误并停止报告生成。

“生成报告”先显示模板选择器。当前显示“CN7c 影像体验测试报告（HTML 参考）”，状态为“已接收，待映射/批准”；状态未到 `approved` 前，只允许选择“通用开发草稿”或生成带“模板验证”水印的预览，正式发布按钮保持禁用。模板详情显示原文件哈希、章节/slot 映射、业务负责人、适用场景、HTML/PDF 输出、依赖离线状态、117/118 对账、渲染快照和校验状态。用户不能在对话或报告页面开启原模板的 contenteditable 编辑模式；事实修改必须回到对应 TestRun、Jira 导入或 Review 流程。

Jira 问题详情在右侧抽屉显示问题编号、状态、影响/修复版本、描述、评论、附件和 Evidence 关联。候选关联明确显示匹配方法和置信度，确认/拒绝动作受角色控制；语义相似候选不得以“已定位证据”措辞展示。

### 13.5 评测业务页面

#### 13.5.1 评测批次列表

- 使用全宽数据表，不使用重复卡片；
- 列包含 TestRun、项目、设备、构建、场景、实验室结果包、数据质量、当前 Workflow、复核和更新时间；
- 顶部提供搜索、场景、状态、项目、构建、时间范围筛选和新建命令；
- 运行中、失败、需复核和数据不足状态同时使用图标、文字和颜色；
- 单击行进入详情，行内只保留取消、重试和更多菜单等高频命令。

#### 13.5.2 新建 TestRun

新建流程采用右侧宽抽屉或独立页面，不使用小型弹窗：

```text
基本信息 -> 导入实验室结果包 -> 页签识别 -> 字段/用例映射 -> 数据质量 -> 启动分析
```

- 项目、设备、构建、场景、规则版本和时区为显式字段；
- 对话上传的 XLSX/CSV/报告自动带入，但用户必须确认项目、版本、主体角色和规则版本；
- 导入预览展示识别到的页签、页签角色、映射/未映射字段、TCID/KEP/KEI 匹配、单位、缺失值、公式、批注、源分和质量阻断；
- 校验失败按页签、行列和单元格定位，不只显示通用 toast；
- 启动前展示即将固定的工作流、规则、公式集和知识版本；
- 未通过硬校验时启动按钮禁用并显示具体阻断项。

#### 13.5.3 TestRun 详情

顶部为紧凑事实带，固定展示 TestRun、项目、设备、构建、场景、规则版本、知识版本、数据完整性和当前状态。主体使用 Tab：

- 概览；
- 实验室数据；
- 数据质量；
- 证据与问题；
- 规则与评分；
- 对比；
- 运行审计；
- 报告。

“实验室数据”按页签、TCID、KEP/KEI、主体和环境展示原始值、标准值、空载/长衰、样本统计及源单元格；“数据质量”集中展示阻断项和处理记录。选中 Evidence 后定位到工作簿单元格、报告页、Jira 或可选附件。“规则与评分”按 KEI、KEP、场景三级展示源分、候选复算分和复核分，每个分数均可展开公式来源、变量、MeasurementResult、代入式、逐项计算和舍入结果。可选日志/截图/录屏放在 Evidence 附件抽屉，不占默认主视图。

#### 13.5.4 Workflow 详情

- 使用与对话运行记录一致的节点状态组件，避免两套状态表达；
- 展示业务节点、attempt、耗时、产物、错误、重试和取消状态；
- 对话产生的 WorkflowRun 和 Web 创建的 WorkflowRun 使用同一详情页；
- SSE 断线自动重连，并通过状态查询补偿；
- 失败节点显示允许的重试、补数据或联系管理员命令。

#### 13.5.5 复核工作台

复核页面采用三栏专业工作区，而不是对话式审批：

```text
候选清单与筛选 | 实验室行/单元格、测量值与证据 | 规则、公式、评分与复核表单
```

- 左栏宽 `280-340px`，中栏占剩余空间，右栏宽 `360-440px`；
- 接受、修正、驳回和数据不足使用明确按钮；
- 修正必须填写原因和变化字段；
- 修正映射、测量值有效性或 Evidence 后先显示“待重新计算”，由服务端生成新的复核 ScoreResult；前端不得本地编辑分数；
- 高风险、低置信度、规则冲突和证据缺失有独立状态条；
- 浏览器宽度不足时改为主内容 + 可切换抽屉，不能把三栏压缩到不可读。

#### 13.5.6 报告

- 报告列表使用表格展示项目、构建、场景、版本、风险、复核、批准和发布状态；
- 报告详情提供结构化预览、版本历史、复核记录、批准和发布状态；
- 每个数值分数同时展示公式、来源、输入、代入、逐项计算和结果；
- 未批准报告持续显示“AI 分析草稿/开发验证”水印和状态；
- 发布动作二次确认目标目录、密级和可读范围；
- 已发布版本只读，修改必须创建新版本。

#### 13.5.7 对比分析工作台

- 列表页按纵向版本、横向竞品、混合对比、状态、产品和场景筛选；
- 详情顶部固定展示基准主体、对比主体、TestRun、规则策略、数据完整性和可比性状态；
- 主体采用“总览、指标对齐、对比结果、图表、Evidence/Jira、复核、报告”Tab；
- “指标对齐”逐项显示 pass/warn/fail、各主体原始值、单位换算、规则版本和不可比原因；
- “对比结果”同时展示 original score 与 normalized score，禁止用视觉样式弱化二者差异；
- 复核人可以排除不可比项、确认限制说明和 Jira 候选关系，但不得直接编辑确定性计算值；
- 从对话打开工作台时保留 ComparisonStudy 和当前图表选择，返回对话后恢复原回答位置。

### 13.6 知识库与知识图谱

#### 13.6.1 知识库文档视图

知识库沿用参考图中的“左树右文档”结构，但目录按影像领域组织，而不是展示本地文件系统：

```text
左侧资源树/筛选                  右侧内容
  正式规则                         标题、版本、密级、状态
    总体模型                       适用范围和来源定位
    KEP / KKEP / NSM               文档/规则正文
    KEI 与评分公式                 公式、变量和结构化字段
  测试用例                         关联关系与版本历史
  历史问题                         原文入口
  受控参考
  候选与隔离（按权限）
```

- 顶部显示总对象数、当前 `indexVersion`、最近导出/导入时间、来源复核截止时间和降级状态；
- 左侧支持搜索、分类、场景、版本、发布区和密级过滤；
- 右侧标题区展示文档名、逻辑路径、版本、状态、密级和来源；
- 正文支持 Markdown、表格、公式、页签/单元格定位和引用跳转；
- 规则公式同时展示规范文本和结构化表达，但机器字段只对有权限角色显示；
- 当前正式、历史、候选和已撤销使用明确文字标签。

#### 13.6.2 文档/图谱切换

知识页面右上角使用带图标的分段控制切换“文档”和“图谱”。两种视图共享当前查询、场景、版本和权限 scope；从文档切到图谱时以当前对象为根，从图谱切回文档时打开当前选中节点对应的文档或详情。

#### 13.6.3 知识图谱视图

- 图谱画布使用主内容区全部可用空间，顶部保留紧凑工具栏和图例；
- 预设视图：场景总览、规则、TestRun、问题追溯和版本演进；
- 节点颜色按实体类型区分，状态使用边框/图标而非新增大量颜色；
- 单击选中，双击或展开按钮加载一跳邻居，详情在右侧抽屉显示；
- 支持搜索定位、类型/关系/版本/风险/复核筛选、路径高亮、折叠、适应视图和重新布局；
- 初始加载、筛选和展开时画布尺寸固定，不因 loading 文案改变；
- 单次节点/关系上限遵循第 9 章，超限要求收窄范围；
- 无权限节点不显示占位、幽灵边或可推断数量。

### 13.7 治理与系统页面

#### 13.7.1 知识治理

- 资料台账、导入批次、来源陈旧状态、候选差异、解析警告、权限、发布批次和回退使用全宽工作区；
- 批准前展示新增、修改、失效的 RuleAtom、公式和关系；
- 阈值、公式、变量、单位、范围、来源定位和计算样例使用结构化 diff；
- 发布检查列表按硬失败、需确认和提示分组；
- 批准、退回、拒绝和回退均使用独立命令并记录原因，不通过对话直接执行。

#### 13.7.2 系统配置

- 展示可编辑的非敏感配置、功能开关、模型别名、存储状态和飞书通道状态；
- 密钥只显示“已配置/未配置”和版本，不显示值；
- 生产高风险配置修改需要二次确认和审计；
- 没有实际保存能力的控件不得出现在首期页面。

#### 13.7.3 运行日志与系统状态

- 日志支持时间、服务、级别、requestId、WorkflowRun 和错误码过滤；
- 默认展示脱敏摘要，不展示消息全文、原文、prompt 或密钥；
- 系统状态显示 API、Worker、队列、知识版本、模型、飞书、存储和备份；
- degraded 状态说明影响范围和降级能力，不只显示红点。

### 13.8 路由与组件边界

建议路由：

```text
/
  -> /chat
/chat
/test-runs
/test-runs/:testRunId
/workflow-runs/:workflowRunId
/comparisons
/comparisons/:comparisonStudyId
/comparison-runs/:comparisonRunId
/jira-issues
/jira-issues/:jiraIssueId
/reviews
/reviews/:findingId
/reports
/reports/:reportId/versions/:version
/knowledge/documents/:documentId?
/knowledge/graph
/governance/knowledge
/governance/report-templates
/settings
/monitor/logs
/monitor/status
```

共享组件至少包括：

- `AppShell`、`SidebarNav`、`TopBar`；
- `ConversationView`、`MessageComposer`、`AttachmentRow`、`RunTrace`；
- `EvidenceLink`、`RuleReference`、`FormulaApplication`、`ScoreResultView`；
- `ComparisonScopeForm`、`ComparabilityMatrix`、`ComparisonResultView`、`VisualizationRenderer`、`ExactValueTable`；
- `JiraIssueDrawer`、`IssueEvidenceLinkReview`、`ReportTemplateSelector`；
- `WorkflowNodeList`、`StatusLabel`、`RiskLabel`；
- `TimelineViewer`、`MediaEvidenceViewer`、`LogEvidenceViewer`；
- `KnowledgeTree`、`DocumentViewer`、`GraphCanvas`、`EntityDrawer`；
- `ReviewForm`、`ReportViewer`、`PermissionGate`。

组件名称不代表允许前端承载业务逻辑。公式计算、状态迁移、权限和发布判断始终由服务端完成。

### 13.9 UI 状态与错误反馈

每个数据区域区分：`initial_loading/refreshing/empty/ready/degraded/forbidden/error`。

- 初次加载使用与最终布局同尺寸的骨架，不用无限 spinner；
- 刷新保留旧内容并显示小型进度，不清空页面；
- 空状态提供一个明确命令，不堆叠说明文案；
- degraded 显示仍可使用的能力和不可用范围；
- forbidden 不泄露资源标题、数量或关系；
- error 显示用户可执行动作和 requestId，不显示栈或内部路径；
- 长任务在对话、任务列表和详情页使用同一状态源，禁止各页面自行推测进度；
- 用户操作成功后以服务器返回状态为准，审批、发布和复核不得只做乐观更新。

### 13.10 响应式与可访问性

- 主要目标为 `1280px` 以上桌面，`1024px` 保持核心流程可用；
- 小于 `1024px` 时左侧导航默认收起，三栏工作区切换为主内容 + 抽屉；
- 移动端支持对话、进度、简单复核、报告摘要和受控链接，不强行压缩复杂数据表、对比图和图谱；
- 输入区适配安全区域，软键盘弹出后发送按钮和当前消息仍可见；
- 交互元素支持键盘焦点、可访问名称和足够对比度；
- 表格列宽、图表/图谱容器、工具栏和图标按钮有稳定尺寸；
- 长 ID、公式、文件名和中文长词可换行或省略，并提供完整 tooltip；
- 所有状态不只依赖颜色；
- 不允许按钮、表格、侧栏、输入区和消息相互遮挡。

### 13.11 前端数据、会话与权限

- TanStack Query 管理服务端状态；表单草稿和输入框内容与服务端事实分离；
- 对话消息通过持久 Conversation/Message 契约读取，Workflow 事件通过 SSE 更新；
- Conversation 只保存用户消息、公开运行事件、结构化回答和业务对象引用，不保存模型思维过程；
- 角色只控制界面可见性，最终授权由 API 判断；
- 前端提交的 scope 只能收窄权限，服务端重新注入最终 scope；
- 不把访问令牌、完整 ACL、S2/S3 原文、完整公式库或受限 Evidence 缓存到 localStorage；
- SSE、查询和会话返回的受限字段不写前端日志、分析埋点或错误上报正文；
- 页面切换时取消无效请求，但不把取消前端请求等同于取消 WorkflowRun；
- 前端错误边界记录 requestId，不记录文件正文、模型输出或敏感对象。

### 13.12 前端验收标准

- 登录后默认进入对话页面，不经过工作台或欢迎页；
- 对话可完成规则问答、文件提交、创建分析、进度查看、结果解释和报告入口六条主流程；
- 运行记录不泄露模型思维、prompt、密钥和受限原文；
- 含分数的回答完整展示公式来源和本次代入过程；
- 对话、测试详情、复核和报告中的 Workflow/ScoreResult 状态一致；
- 知识文档与图谱共享查询和选中上下文；
- Playwright 在 `1440x900`、`1920x1080`、`1024x768` 和 `390x844` 视口执行截图回归；
- 桌面和移动视口无文字裁切、横向溢出、输入区遮挡、面板重叠和空白图谱；
- 图谱在桌面和移动降级视图中通过非空节点/边断言和截图检查；
- 键盘可完成对话发送、导航、展开运行记录、打开来源和提交允许的复核动作；
- 演示数据、候选分、复核分、正式分和未批准报告均有不可混淆的文字标识。

## 14. 飞书通道详细设计

### 14.1 职责与授权分离

| 身份/职责 | 用途 | 不得用于 |
|---|---|---|
| 知识导出责任人 | 已脱敏 | 扩大原文权限、代替系统审批、把文件发送到非受控位置 |
| 机器人应用身份 | 收发消息、读取消息资源、更新卡片 | 自动读取任意知识空间、代替用户审批权限 |
| 最终用户绑定 | 确定业务角色和数据 scope | 获取 App Secret 或服务身份权限 |

首期知识导入不保存个人飞书凭据。开发阶段和试点阶段使用不同的导出责任人、受控目录和来源清单；机器人应用仍按开发/试点环境使用不同配置。后续若启用飞书知识 API，必须新增独立的只读应用身份，不能复用机器人消息权限。

### 14.2 事件接收

优先 WebSocket 长连接；Webhook 作为部署选项，单环境二选一。Webhook 模式验证签名、Verification Token、时间戳和重放窗口。SDK 原始事件先映射为内部 DTO，业务代码不依赖 SDK 对象。

处理次序：持久去重 -> 快速确认平台 -> 异步鉴权与路由 -> 更新消息/卡片。不得在平台要求的 ACK 窗口内运行模型或大文件解析。

### 14.3 消息路由

| 输入 | 识别 | 路由 |
|---|---|---|
| 单聊文本 | 命令/自然语言 | 知识问答、进度查询或帮助 |
| 群聊 @文本 | 必须 @机器人且群白名单 | 同上，按群聊 scope |
| 图片/文件 | MIME、大小、上下文命令 | 候选知识或指定 TestRun 上传 |
| 卡片动作 | action ID、resource ID、rowVersion | 复核/取消/打开 Web |
| 消息撤回 | messageId | 有条件取消关联运行 |

自然语言意图不确定时返回可执行选项，不猜测把文件发布为知识。文件默认进入候选区；只有显式绑定 TestRun 且权限通过时作为测试材料。

### 14.4 卡片视图

- 任务卡片：场景、构建、当前阶段、进度、证据/问题数量、风险、耗时、失败摘要、Web 链接；
- 复核卡片：只显示可披露摘要，按钮为接受、驳回、数据不足、打开 Web 修正；高风险修正不在小卡片内完成；
- 报告卡片：报告状态、版本、风险、批准人和受控链接；草稿明确标识非正式；
- 卡片更新失败时发送一次普通文本降级，避免循环重试刷屏。

卡片操作携带 action token、resource ID、rowVersion 和 idempotency key。服务端重新鉴权并验证当前状态。

### 14.5 文件下载

1. 校验消息用户、群组、文件资源和目标用途；
2. 获取短期资源凭据，不写日志；
3. 流式下载到随机临时文件并限制字节数；
4. 计算哈希、检测 MIME/magic bytes，必要时查杀；
5. 通过 API 完成上传会话；
6. 清理临时文件和资源凭据；
7. 全链路只记录脱敏标识、哈希、大小、状态和错误码。

### 14.6 限流与降级

- 按 tenant、user、chat 和全局设置令牌桶；
- 查询、上传、分析、卡片操作使用不同额度；
- 飞书 API 429 尊重 Retry-After 并指数退避；
- 模型或 Worker 不可用时仍可返回系统状态和已有报告链接；
- 飞书通道不可用不影响 Web 入口和后台任务执行。

## 15. 权限与安全设计

### 15.1 角色

| 角色 | 主要权限 |
|---|---|
| `system_admin` | 配置、账号、运行、备份；不默认拥有所有 S3 内容阅读权 |
| `knowledge_admin` | 候选知识、关系审批和发布 |
| `scene_owner` | 场景范围、样本、规则版本和报告批准 |
| `annotator` | 金标标注，不查看验收模型输出 |
| `reviewer` | Finding/报告复核，不得复核自己独立标注的正式金标 |
| `arbitrator` | 处理标注/复核分歧 |
| `report_publisher` | 将已批准报告发布到配置目标 |
| `tester` | 创建 TestRun、上传材料、查看授权结果 |
| `viewer` | 只读授权知识、图谱和报告 |

开发阶段项目技术负责人可以绑定临时组合角色，但审计必须显示 `development_override`；试点迁移时清除临时授权并按正式角色实名重配。

### 15.2 授权判定

```text
allow = authenticated
    AND role_allows(action)
    AND resource_scope subset_of user_scope
    AND classification <= clearance
    AND source_permission_allows
    AND resource_status_allows(action)
```

默认拒绝。S3 节点的名称、摘要、关系和数量同样受控。系统管理员的运维权限与内容阅读权限分离。

### 15.3 凭据

- 开发使用本机受控环境变量或公司批准凭据存储；内网使用 secret 管理或受限挂载文件；
- 数据库只保存 `credential_ref`，不保存密钥值；
- `.env.example` 只含空值和说明；
- 密钥不进入源码、日志、报告、知识索引、备份和迁移包；
- 启动时对必需凭据做存在性检查，不输出其值；
- 轮换后新请求使用新版本，旧 Worker 任务不得长期持有明文凭据。

### 15.4 输入安全

- API JSON Schema、大小和深度限制；
- SQL 只使用参数化语句；动态排序字段使用白名单；
- 文件路径使用 `resolve + relative` 验证在数据根目录内；
- URL 获取只允许飞书或配置域名，防止 SSRF；
- 文件名、消息、文档和日志均视为不可信数据，不拼入 system prompt、shell 或 HTML；
- 报告渲染进行 HTML/Markdown 消毒；
- 用户提供的 HTML 模板视为不可信源代码：导入阶段只解析 DOM/CSS/文本结构，不执行脚本；蒸馏时删除 `script`、`contenteditable`、`on*` 事件、下载/网络能力和未知 URL；批准的图表代码由系统自身版本化模块提供；
- HTML 预览在隔离来源的 sandbox iframe 中加载，默认禁止表单、弹窗、顶层导航、下载和网络连接；正式 HTML/PDF 渲染必须在无外网环境通过；
- Tool 子进程运行低权限用户，容器/内网生产镜像不包含通用 shell 工具入口给 Agent。

### 15.5 Prompt 注入防护

- 来源文档和用户材料只作为 data 内容，系统消息明确其不得改变工具、权限和工作流；
- Tool 由 Registry 白名单决定，模型输出不能新增工具；
- 检索结果携带来源和权限元数据，模型不可覆盖；
- “忽略规则、发布报告、读取其他文件”等材料内指令不执行并记录安全事件；
- 高权限命令永不作为 Agent Tool；
- 对典型间接注入样例建立安全回归集。

### 15.6 数据外发

模型请求只发送完成当前节点所需的最小数据。provider 必须在企业批准清单中并配置允许密级。报告外发默认禁止；脱敏副本必须经过业务和信息安全审批，移除内部日志、设备标识、人员信息、未发布版本和受限链接。

## 16. 可观测性与运行可靠性

### 16.1 结构化日志

统一字段：`timestamp/level/service/environment/requestId/correlationId/workflowRunId/agentRunId/toolRunId/userIdHash/event/errorCode/durationMs`。日志正文不含密钥、完整消息、完整原文、设备明文 ID 或模型思维过程。

日志按服务和日期滚动，开发可输出控制台，内网接入公司日志系统。`audit_events` 与普通运行日志分离，审计只追加。

### 16.2 指标

| 维度 | 指标 |
|---|---|
| API | 请求数、错误率、P50/P95、活跃上传、SSE 连接 |
| Queue | pending/running/dead 数、等待时长、lease 超时、重试数 |
| Workflow | 成功率、各节点耗时、取消率、数据不足率 |
| Agent | Token、成本、工具步数、Schema 失败、预算超限、provider 错误 |
| Tool | 成功率、超时、解析失败、输入格式分布 |
| Knowledge | 当前版本、陈旧时长、构建时长、解析/分块 Provider 与版本、DocMind 任务耗时/失败/24小时结果固化、OpenSearch QPS/429、Chunk 覆盖率/重复率/定位失败、Top-5、降级次数 |
| Feishu | 消息成功率、重复数、未授权拦截、卡片失败、重连次数 |
| Security | 越权尝试、注入命中、无效文件、发布拦截 |

### 16.3 健康与告警

- Liveness 只判断进程；Readiness 检查数据库可写、当前知识索引可读、数据根目录和必要配置；外部模型/飞书失败显示 degraded，不一定让 API 不就绪。
- 告警：当前索引不存在、知识超过陈旧阈值、队列 dead job、数据库备份失败、磁盘不足、连续模型失败、飞书断连、未批准发布尝试和 S3 越权。
- 每个告警带 runbook 链接和 correlation ID。

### 16.4 重试矩阵

| 类型 | 是否重试 | 策略 |
|---|---|---|
| 输入/Schema/权限/状态冲突 | 否 | 返回用户修正 |
| 模型限流/超时/5xx | 是 | 最多 3 次指数退避加抖动 |
| 飞书 429/5xx | 是 | 遵循 Retry-After，幂等操作 |
| 文件不存在/哈希错误 | 否 | 标记无效，要求重传 |
| Document Mind 提交/查询/取结果 429、超时或 5xx | 是 | 按 Provider Job ID 和请求哈希幂等重试；成功结果立即固化；接近 24 小时结果窗口时升级告警并阻断静默丢失 |
| Document Mind 输出 Schema/定位/覆盖率失败 | 否 | 原始响应入受控隔离区，不进入 OpenSearch 切片或正式知识发布 |
| 外部分块 API 429/超时/5xx | 是 | 遵循 Retry-After，按请求哈希幂等重试，达到上限切降级 Provider 或转人工 |
| 外部分块输出 Schema/定位/覆盖率失败 | 否 | 进入候选隔离区，不写发布索引 |
| Tool 超时 | 有条件 | 幂等工具最多 1 次；大文件建议转人工 |
| PostgreSQL serialization/deadlock/connection pool exhausted | 有条件 | 按错误类型短退避；事务最多重试 2 次，持续失败告警 |
| 发布外部副作用 | 是 | 依赖幂等键和外部引用查询 |

### 16.5 数据库并发

- API 写事务保持短时，不在事务内调用模型、飞书、文件系统或外部解析进程；
- Worker 大结果先写文件，再用短事务登记引用；
- 知识构建写独立临时数据库/Schema，完成校验后通过 release 指针切换；
- jobs 的事实状态写 PostgreSQL，Redis Streams 只做唤醒和消费组传递，领取使用 `FOR UPDATE SKIP LOCKED` 与 lease；
- 监控连接池利用率、锁等待、deadlock、复制延迟、Redis pending entries、对象存储失败率和数据库存储增长；
- 生产不维护 SQLite/PostgreSQL 双写；本地 SQLite 仅作为测试适配器，迁移使用一次性导出、校验和切换窗口。

## 17. 配置、部署与迁移

### 17.1 配置分层

优先级：命令行显式参数 > 环境变量 > 环境配置文件 > 代码默认值。密钥只允许环境变量或 Credential Provider，不进入普通配置文件。

配置组：

| 前缀 | 示例 | 说明 |
|---|---|---|
| `APP_` | `APP_ENV`、`APP_BASE_URL` | 环境和公开地址 |
| `API_` | `API_HOST`、`API_PORT` | API 监听，开发默认回环 |
| `DATA_` | `DATA_ROOT`、`UPLOAD_MAX_BYTES` | 数据根和文件限制 |
| `DB_` | `DB_URL`、`DB_POOL_MAX`、`DB_STATEMENT_TIMEOUT_MS`、`DB_SSL_MODE` | PostgreSQL 连接、池和超时 |
| `REDIS_` | `REDIS_URL`、`REDIS_STREAM_GROUP`、`REDIS_CACHE_TTL_SEC` | 队列、缓存和协调；不保存唯一事实 |
| `STORAGE_` | `STORAGE_ENDPOINT`、`STORAGE_BUCKET_PRIVATE`、`STORAGE_BUCKET_PUBLIC`、`STORAGE_REGION` | S3 兼容对象存储和逻辑 URI |
| `PARSER_` | `PARSER_PROVIDER=docmind`、`PARSER_ENDPOINT`、`PARSER_REGION`、`PARSER_PROFILE`、`PARSER_TIMEOUT_MS`、`PARSER_RESULT_TTL_HOURS`、`PARSER_ALLOWED_CLASSIFICATIONS`、`PARSER_CREDENTIAL_REF` | Document Mind 异步解析、结果固化、超时和密级白名单 |
| `CHUNKING_` | `CHUNKING_PROVIDER=opensearch`、`CHUNKING_ENDPOINT`、`CHUNKING_WORKSPACE`、`CHUNKING_SERVICE_ID=ops-document-split-001`、`CHUNKING_PROFILE`、`CHUNKING_TIMEOUT_MS`、`CHUNKING_ALLOWED_CLASSIFICATIONS`、`CHUNKING_CREDENTIAL_REF` | OpenSearch 文档切片、版本 profile、超时、配额和密级白名单 |
| `KNOWLEDGE_` | `KNOWLEDGE_IMPORT_ROOT`、`KNOWLEDGE_CURRENT_RELEASE`、`KNOWLEDGE_SOURCE_REVIEW_DAYS` | 受控导入目录、当前版本和来源复核周期 |
| `MODEL_` | `MODEL_PRIMARY_ALIAS`、`MODEL_CANDIDATES_FILE`、`MODEL_TIMEOUT_MS`、`MODEL_BUDGET`；每个 Profile 含 provider、endpoint、model_id、api_version、region、channel_type、allowed_classifications、credential_ref | 对话/Agent 的有序模型候选池；中转站必须显式标记，不允许伪装为官方 Provider |
| `FEISHU_KNOWLEDGE_` | 可选 API 适配器开关、凭据别名、白名单 | 首期默认关闭，仅后续增强使用 |
| `FEISHU_CHANNEL_` | app、event mode、tenant/chat whitelist | 机器人通道 |
| `WORKER_` | concurrency、lease、heartbeat | Worker |
| `SECURITY_` | session、allowlist、classification policy | 安全策略 |
| `FEATURE_` | graph/vector/feishu/report publish/formal scoring/external embedding/external rerank/source sync/vision/security scan | 功能开关；正式评分和所有 `candidate_disabled` 外部 API 默认关闭 |

启动时使用 Schema 校验配置，未知枚举、相对数据根、生产默认密钥或同时启用飞书 WebSocket/Webhook 均拒绝启动。

### 17.2 数据目录

```text
data/
  migrations/
  index/
    current.json
  sources/
    <source>/<artifact>/<hash>/
  knowledge_import/
    inbox/<exportBatchId>/
    processing/
    accepted/
    rejected/
  uploads/
    staging/
    accepted/
    quarantine/
  test_runs/
    <testRunId>/raw/
    <testRunId>/derived/
  reports/
    <reportId>/<version>/
  logs/
  backups/
  tmp/
```

所有 URI 由 Storage 接口生成。数据库不保存与某台电脑绑定的绝对路径，统一保存 `storage://bucket/key` 形式的逻辑 URI。开发环境可使用 LocalStorageAdapter，企业环境默认使用 S3 兼容对象存储。数据库只保存元数据、哈希和引用，不保存大文件正文。

### 17.3 本地开发

推荐命令：

```text
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn apps.api.main:app --reload --port 8000
uv run pytest
uv run pytest tests/contracts
pnpm --dir apps/web test:e2e
uv run python -m knowledge_cli import --batch <export-batch-directory>
uv run python -m knowledge_cli build --release-candidate <candidate-id>
```

前端使用 `pnpm --dir apps/web dev`，后端使用 `uv run` 启动 FastAPI、Worker、Scheduler 和必要模拟服务；飞书、真实模型和真实大文件通过显式 profile 开启，不是默认单测依赖。开发样例使用脱敏 fixture，真实 S2/S3 文件不进入 Git。

### 17.4 内网部署

逻辑服务：`reverse_proxy/web/api/worker/scheduler/feishu_channel/postgresql/redis/object_storage`。PostgreSQL、Redis 和对象存储使用公司托管服务或独立持久化卷；API、Worker 和 Scheduler 通过连接池访问，不共享数据库文件卷。开发 Compose 可以启动单节点依赖，生产通过高可用部署模板或公司平台托管。

Docker Compose 只负责进程和卷，不承载密钥明文。容器以非 root 用户运行，文件系统除数据目录外只读，限制 Linux capabilities。可选媒体工具仅在启用对应附件适配器时进入 Worker 镜像；API 和 Web 镜像不包含此类工具。

### 17.5 备份与恢复

备份内容：业务数据库一致性快照、当前/上一知识 manifest、来源台账、报告批准版本、配置模板和必要文件清单。大文件可按存储系统快照或增量策略处理。

业务数据库使用 PostgreSQL `pg_dump`/基础备份 + WAL/PITR；知识库保存 release manifest，并允许从来源和业务库重建。Redis 只按需要保留 AOF/RDB，不把 Redis 备份当作业务事实备份。对象存储启用版本化、生命周期和跨区域/公司备份策略。备份完成计算哈希、生成 manifest，并执行周期性恢复演练。

恢复流程：

1. 停止写入或部署到隔离恢复环境；
2. 校验备份 manifest 和哈希；
3. 恢复 PostgreSQL 到指定时间点并运行 schema、约束和关键业务完整性检查；
4. 恢复或重建知识索引，核对 current `indexVersion`；
5. 校验文件引用、权限 scope、报告哈希和审计连续性；
6. 启动服务并运行 smoke test；
7. 记录恢复人、时间、备份 ID、RTO 和问题。

建议初始目标：业务库 RPO 24 小时、RTO 4 小时；试点前由责任团队确认并按需要收紧。

### 17.6 导出与导入

迁移包不含真实凭据；默认也不含未获许可的 S2/S3 原始文件。结构：

```text
migration_package/
  manifest.json
  database/postgresql.dump
  sources/source_ledger.json
  knowledge/release_manifest.json
  configs/.env.example
  configs/*.example.yaml
  scripts/
  docs/runbooks/
  checksums.sha256
```

导入先在隔离目录校验版本、哈希和目标路径，再恢复。配置正式知识导出责任人和受控目录后，使用获批导出文件及来源 manifest 全量重建；不能直接把开发者个人下载目录或缺少来源清单的索引当成试点正式索引。

### 17.7 迁移演练退出条件

- 干净环境按文档完成安装，无原开发者绝对路径和手工补丁；
- 接手人独立执行启动、健康检查、知识重建、TestRun、复核、报告和恢复；
- 个人飞书凭据不进入系统，密钥扫描结果为 0，`.env.example` 无真实值；
- 数据库 migration 从空库和上一交付版本均成功；
- 来源权限和当前索引通过抽检；
- 演练问题全部有 owner、优先级和处理结论。

## 18. 测试设计

### 18.1 测试金字塔

| 层 | 工具 | 范围 | CI |
|---|---|---|---|
| 单元测试 | pytest、pytest-asyncio | 状态机、页签分型、字段/用例映射、单位换算、规则匹配、评分、校验和权限函数 | 每次提交 |
| Schema/契约 | pytest + Pydantic/JSON Schema/OpenAPI | API、Event、Agent、Tool、Skill 兼容 | 每次提交 |
| Repository 集成 | 临时 PostgreSQL | migration、约束、事务、任务租约、权限过滤、租户隔离 | 每次提交 |
| API 集成 | httpx `ASGITransport`/FastAPI TestClient | 鉴权、幂等、状态迁移、错误模型 | 每次提交 |
| Worker 集成 | FakeModel/FakeTool/fixture | 恢复、重试、取消、预算、输出校验 | 每次提交 |
| Web 组件/E2E | Testing Library/Playwright | 核心页面和端到端流程 | PR/每日 |
| 受控外部集成 | 真实模型/飞书/大文件 | SDK、网络、质量和性能 | 手工或计划任务 |
| 安全 | 自定义 + 依赖扫描 | 文件、路径、SSRF、注入、越权、密钥泄露 | PR/发布 |
| 金标回归 | 领域评测脚本 | 检索、数据映射、规则解释、评分复算、对比和报告一致性 | Skill/规则/模型变更 |

### 18.2 必测状态机路径

- 每个合法迁移、每个非法迁移、并发 rowVersion 冲突；
- 相同 Idempotency-Key 重放、不同请求复用相同 key；
- Worker 在节点执行前/后崩溃、lease 过期重领；
- 取消在 queued、tool running、model request、waiting human 各阶段；
- Review 重复提交、旧卡片点击、越权复核；
- 报告未批准发布、批准版本被修改、发布重试和撤销。

### 18.3 知识测试

- 导出批次 manifest 缺字段、路径逃逸、哈希不符、格式/MIME 不一致或来源链接缺失时进入隔离区；
- 同一 `sourceUri + sourceVersion` 的 Markdown/DOCX/PDF 正确归为一个 source bundle，不产生三份等权知识；
- DOCX 标题、列表和表格结构保留；XLSX 多页签、隐藏/废弃状态、合并单元格、公式、显示值和单元格定位保留；CSV 编码和分隔符错误可定位；
- Document Mind 契约测试覆盖本地流/受控 URL 提交、异步状态、失败状态、增量结果、24 小时结果固化、Markdown、页码/坐标、表格、公式/VLM profile、150 MB/1.5 万页前置限制和取消；
- OpenSearch 切片契约测试覆盖 text/HTML/Markdown、8 MB 前置限制、QPS 2/429、父子节点、rich_texts、need_sentence、超限章节拆批、VPC Endpoint、Provider 输出缺字段和重复切片；
- 同一 Source Artifact、Parser Profile、Chunking Profile 重跑产生可解释的请求/响应哈希；Provider 结果漂移进入候选差异，不静默替换当前索引；
- `candidate_disabled` Provider 在默认配置下不加载凭据、不产生 DNS/HTTP 请求，误启用时启动失败；
- 新导出版本生成差异和 `supersedes`，不覆盖已发布历史版本；超过来源复核周期后显示陈旧提醒；
- 当前 V1.1 与历史 V1.0 的选择正确；
- 每个可计算 RuleAtom 的公式都能定位到权威文档章节、页面或页签/单元格，原文哈希变化会阻断评分；
- KEP/KKEP/NSM 包含关系校验；
- 候选批注和废弃页签不进入正式答案；
- 缺产品/机型/入口/时间时返回 scope 不足；
- 两条当前规则冲突时不自动裁决；
- S2 用户无法推断 S3 节点、关系或数量；
- 向量关闭/失败时 FTS 与规则查询可用；
- 构建失败后上一索引继续服务；
- 删除、撤权、版本失效后当前投影正确移除。

### 18.4 实验室数据与评分 Tool 测试

每个 Tool 维护：正常、小文件、空文件、损坏文件、超大文件、不支持编码、超时、取消、路径穿越、错误单位和未知格式 fixture。工作簿测试覆盖隐藏页签、合并单元格、多行表头、公式与显示值、批注、重复 TCID、缺失字段、废弃页签、候选页签、空载/长衰列、多设备列和来源单元格定位。

当前本地 `基础体验打分模型_测试用例_数据采集.xlsx` 作为首个真实 contract fixture：断言“拍中竞品数据采集（废弃）”不会进入当前结果，“Sheet8”保持 candidate，批注不会更新规则，三个主要用例页能提取 TCID/步骤/标准，结果页能保留设备列、公式和空载/长衰值。解析/映射质量与 Agent 解释质量分开统计，避免用模型掩盖数据错误。

评分计算器单独建立参数化测试，覆盖等于阈值、分段边界上下一个最小单位、固定扣分、分段线性、权重归一、封顶/兜底、负值、缺失变量、单位换算、舍入顺序和等级映射。每条正式公式至少使用一组权威文档或专家确认样例验证；同一输入、规则、公式和计算器版本必须得到完全一致的 ScoreResult 与结果哈希。

### 18.5 Agent Runtime 测试

FakeModel 脚本化返回以下路径：无 Tool 直接成功、多轮 Tool、非法 Tool、越权 Tool、非法 JSON、引用不存在、重复失败、模型超时、限流、Token 超限、主动取消。断言事件序列、审计、重试次数和业务状态。

### 18.6 飞书测试

- 单聊问答、群聊 @、非 @忽略、机器人自身消息忽略；
- 重复/乱序/补发事件，重连后不重复建单；
- 文件下载、哈希失败、超限和临时清理；
- 未授权用户/群组、S3 越权、旧卡片和重复点击；
- 进度卡片、普通文本降级、撤回取消；
- Web 和飞书查看同一 WorkflowRun 状态一致。

### 18.7 安全测试

- ZIP Slip、符号链接、绝对路径、设备路径和压缩炸弹；
- SQL 注入、XSS/Markdown 注入、SSRF、任意命令、恶意日志/文件名；
- Prompt 内要求绕过权限、调用隐藏 Tool、发布报告和读取其他路径；
- API 前端隐藏按钮绕过、IDOR、scope 篡改、卡片伪造；
- 日志、错误、报告、备份和迁移包中的密钥/个人凭据扫描；
- S3 节点通过图谱邻接和数量统计侧信道泄露。

### 18.8 E2E 验收场景

两个首期场景各至少覆盖：

1. 正常样例：实验室结果完整，完成用例映射、质量校验、公式评分和来源单元格追溯；
2. 异常样例：测量结果低于规则要求，解释规则和公式、关联候选 Jira、生成带来源与代入过程的候选分，复核后生成复核分和报告；
3. 数据不足：字段、单位、样本、环境或公式来源缺失，明确 limitation 和补充建议；
4. 高风险：强制复核，不能绕过；
5. 规则冲突：进入治理待办，不给唯一规则结论；
6. 越权用户：Web、飞书、图谱和报告均拦截。

新增跨 TestRun 验收场景：

7. 纵向可比：同产品两个版本完成指标对齐、差值计算、趋势图、公式和 Evidence 跳转；
8. 规则版本不同但原始指标完整：同时保留 original score，并按冻结规则生成 normalized score；
9. 规则版本不同且原始指标缺失：明确不可归一化，不输出误导性总分趋势；
10. 竞品不可比：环境、步骤或单位无法对齐时阻断排名并返回差异字段；
11. Jira 候选关系：语义匹配只进入 candidate，人工确认后才可进入报告；
12. HTML 参考模板未批准：只能生成带“模板验证/非正式”标识的预览或通用开发草稿，不能批准发布；
13. HTML 模板映射完成：必填 slot、图表和表格全部映射，遗留 CN7c/Reno15/固定版本/固定日期/硬编码统计为零；公网请求、编辑/下载脚本和内联事件处理器为零；
14. 图表一致性：图表、精确值表、API 和报告使用相同 datasetHash 与数值。
15. Jira 数量对账：导入 118 条而报告纳入 117 条时必须列出被排除问题及规则；无解释则阻断渲染。
16. GO/NO GO：没有已批准准出规则或人工批准时只显示“待判定”，模型文本不得触发 NO GO。

### 18.9 验收指标映射

| 指标 | 计算来源 | 门禁 |
|---|---|---|
| 实验室结果导入完整率 100% | 有效页签记录数与导入/拒绝/隔离记录对账 | 结果包准入门禁 |
| 关键字段映射正确率 >= 95% | 人工确认工作簿金标 | M2 试点门禁 |
| 废弃页签进入当前评分数 0 | 页签角色约束与回归测试 | 评分/对比硬门禁 |
| 质量阻断数据误评分数 0 | blocker 与 ScoreResult 约束 | 评分硬门禁 |
| 测量值来源定位完整率 100% | MeasurementResult 到工作簿单元格/报告页引用校验 | 评分/报告硬门禁 |
| 源分与复算分差异披露率 100% | source_score 和 ScoreResult 差异检查 | 回答/报告硬门禁 |
| 来源可追溯率 100% | 报告 Finding 与 Evidence/Rule FK 校验 | 发布硬门禁 |
| 公式来源可追溯率 100% | ScoreItem 到 RuleAtom、权威文档和定位的引用校验 | 评分/报告硬门禁 |
| 评分复算一致率 100% | 同输入、公式和计算器版本的结果与哈希比对 | 评分发布硬门禁 |
| 分数回答公式应用完整率 100% | 公式、来源、变量、Evidence、代入、步骤、舍入和结果字段校验 | 回答/报告硬门禁 |
| 检索 Top-5 >= 90% | 冻结问答集 | 知识/Skill/排序发布门禁 |
| 证据引用完整率 >= 95% | 金标和报告抽检 | 试点门禁 |
| 专家复核一致率 >= 80% | 独立金标 Review | 正式口径冻结后生效 |
| 高风险拦截 100% | 状态机测试和审计查询 | 发布硬门禁 |
| 未批准报告拦截 100% | API/状态机/安全测试 | 发布硬门禁 |
| 工作流成功率 >= 95% | 生产/试点指标，排除已定义外部不可用 | 试点观察 |
| 图谱 P95 <= 2s | 500 节点/1000 关系以内基准 | 试点门禁 |
| 飞书重复建单 0 | 去重约束与集成测试 | 试点门禁 |
| 报告整理耗时下降 >= 30% | 同类样例人工基线对比 | 第 3/4 月评估 |
| 可比性校验执行率 100% | ComparisonRun 每个结果存在 comparability_checks | 对比结果硬门禁 |
| 归一化评分来源完整率 100% | normalized score 到原始指标、Evidence、规则公式和计算器版本 | 对比/报告硬门禁 |
| 不可比数据误排名数 0 | fail/not_available 项进入排名的约束和回归测试 | 对比结果硬门禁 |
| 图表/表格/报告数据一致率 100% | datasetHash、factsHash 和数值逐项比对 | 回答/报告硬门禁 |
| Jira 正式关联确认率 100% | 报告引用的 IssueEvidenceLink 状态检查 | 报告发布硬门禁 |
| 报告模板必填字段完整率 100% | required_sections、placeholder 和渲染校验 | 报告发布硬门禁 |
| 未批准模板正式发布数 0 | template validation/status 与发布状态机测试 | 发布硬门禁 |
| HTML 模板样例硬编码残留数 0 | 产品名、竞品名、版本、日期、分数、问题数和结论扫描 | 模板批准硬门禁 |
| HTML 报告外部网络请求数 0 | CSP、依赖清单和离线渲染测试 | 模板批准/内网部署硬门禁 |
| Jira 报告数量对账率 100% | import_count = included + excluded，并列出排除原因 | 报告渲染硬门禁 |
| GO/NO GO 来源完整率 100% | 准出 RuleAtom、reviewed ScoreResult、审批记录 | 报告批准硬门禁 |

### 18.10 Definition of Done

单个开发任务完成需满足：

- 验收条件逐条通过；
- 代码、类型、Schema、migration 和文档同步；
- 新行为有对应单元/契约/集成测试；
- lint、typecheck、test、build 通过；
- 权限、日志、错误、幂等和迁移影响已检查；
- 无真实密钥、S2/S3 原文或个人绝对路径进入 Git；
- Codex review 无未解决 P0/P1，P2 有明确处理结论；
- 演示或验证证据记录在任务文件，不只在聊天中口头说明。

## 19. Codex 与 Cursor 协作开发规范

### 19.1 职责边界

| 角色 | 负责 | 不负责 |
|---|---|---|
| Codex | 总计划、阶段拆解、接口/状态/数据基线、任务说明、进度台账、风险、代码 review、测试与阶段验收 | 在 Claude 执行期间同时修改同一任务文件；以未验证的描述代替验收 |
| Cursor | 按已批准任务实现、补测试、运行验证、更新任务结果和必要技术文档 | 擅自扩大范围、修改冻结规则/接口、跳过失败测试、直接发布业务结论 |
| 业务/接手团队 | 规则、样例、角色、权限和验收口径确认 | 由模型替代正式审批 |

Codex 既管理进度也可修复阻塞性小问题，但必须在任务台账中标明实际实施者，避免双 Agent 对同一文件并发修改。

### 19.2 单一事实源

```text
docs/plans/MASTER_PLAN.md         # 总体阶段、里程碑、燃尽和风险
docs/plans/DECISION_LOG.md        # 已冻结/待确认决策索引
docs/tasks/TASK-<id>.md           # 单任务契约和实施记录
docs/adr/ADR-<id>.md              # 技术决策
contracts/                        # Python Pydantic/JSON Schema 接口事实源
migrations/                       # 数据库事实源
```

聊天内容不作为唯一事实源。任何影响范围、接口、状态、数据或验收的决定在下一次开发任务前落库。

### 19.3 任务模板

```markdown
# TASK-<id> <标题>

状态：todo | ready | in_progress | review | blocked | done
负责人：Cursor
审查人：Codex
关联里程碑：M0/M1/M2/M3/M4

## 背景与目标
## 范围
## 非范围
## 输入与依赖
## 第三方来源与许可证（如适用）
## 需要修改的模块
## 契约/数据/状态影响
## 验收条件
## 必测用例
## 风险与回滚
## 实施记录
## 验证结果
## Codex Review
```

每个任务控制在 Cursor 一次可完整理解和验证的范围，建议 0.5 至 2 个开发日。跨 3 个以上领域包或同时改状态机、数据库、API、前端的任务必须拆分。

### 19.4 工作循环

1. Codex 阅读当前代码、测试和 MASTER_PLAN，创建/更新任务；
2. Codex 冻结任务的输入、输出、非范围、验收和必测用例；
3. Cursor 先复述影响面和计划，发现冲突写入任务，不擅自改基线；
4. Cursor 实现、补测试、运行命令并填写实施记录；
5. Codex 基于 diff、测试和实际运行证据 review；
6. 有问题回到同一任务，注明 finding；
7. 所有 DoD 满足后 Codex 标记 done，更新总体进度和风险；
8. 里程碑结束执行阶段验收和回归，不把“代码合并”当作阶段完成。

### 19.5 变更控制

以下变更必须先创建 ADR 或设计变更，再交 Claude 实施：

- 新增运行时、数据库、消息系统、框架或模型 provider；
- 修改状态机、权限、规则版本策略和报告治理；
- 破坏 API/Event/Agent/Tool Schema 兼容；
- 修改 PostgreSQL Schema、Redis 队列语义、对象存储边界或数据库拓扑；
- 引入生产 Agent 高权限 Tool；
- 变更验收指标或首期场景。

引入第三方代码或移植 FastGPT 代码时，必须记录源仓库、commit、文件范围、许可证和变更说明；不得删除或伪造第三方版权、许可证或 NOTICE 信息。对外产品可以使用自有品牌和自有界面，但第三方合规材料必须随源码、构建产物或交付包按适用范围保留。

紧急缺陷可先修复安全/数据问题，但事后必须补任务、根因和回归测试。

### 19.6 Review 优先级

| 级别 | 定义 | 处理 |
|---|---|---|
| P0 | 数据泄露、权限绕过、正式规则/报告错误发布、不可恢复数据损坏 | 立即停止交付和相关运行 |
| P1 | 核心流程错误、证据不可追溯、状态机/幂等破坏、测试硬门禁失败 | 合并前必须修复 |
| P2 | 边界缺失、可恢复性/可维护性风险、重要测试缺口 | 当前任务修复或明确进入下一任务 |
| P3 | 小范围可读性、非阻塞体验问题 | 可进入 backlog |

### 19.7 进度度量

Codex 每个工作日或每个任务完成后更新：

- 里程碑完成率只按已通过验收的任务点数计算；
- 当前 in-progress、blocked、review 项；
- 关键路径和阶段门禁；
- 新增/关闭风险；
- 自动化测试通过数、失败数和质量指标趋势；
- 实际交付与 Demo/模拟能力的区别。

不使用代码行数或聊天轮次表示进度。

### 19.8 计划与阶段评审节奏

- 每个里程碑开始：Codex 把本详细设计拆成任务依赖图，冻结本阶段范围、退出标准和阶段门禁；
- 每周开始：从 ready 队列选择不超过团队容量的任务，明确本周演示面和风险验证项；
- 每个任务结束：Cursor 提交实现与验证记录，Codex review 并更新 MASTER_PLAN；
- 每周结束：运行主干回归，演示真实完成能力，区分 mock、POC、可用和已验收；
- 里程碑结束：执行阶段测试、权限检查、数据/迁移检查和未完成项审计，由 Codex 出具阶段结论；
- 阶段未达到退出条件时不得仅因日历到期标记完成，未完成项必须重新计划并说明对关键路径的影响。

阶段评审记录至少包含：已交付物、验收证据、指标、已知限制、未关闭 P0/P1/P2、门禁状态、范围变化、下一阶段输入和负责人。

## 20. 实施计划与工作包

### 20.1 里程碑定义

| 里程碑 | 时间 | 退出标准 |
|---|---|---|
| M0 Dify 基础问答 Demo 与契约 | 第 1 周 | 唯一 Dataset、`basic_qa` Agent、20-30 条金标问答、FastAPI Dify Gateway 和 ParsedQuery/AgentRouter Schema 通过验收 |
| M1 知识与数据基座 V1 | 第 1 月 | Pre/Capture 资料台账、规则原子试点、检索/图谱/飞书 POC、真实样例数据字典 |
| M2 实验室结果与评分 POC | 第 2 月 | 受控结果包能产出可复核 MeasurementResult、质量检查和公式评分；阻断数据不评分 |
| M3 工作流与移交 V1 | 第 3 月 | 单批次全链路、对比分析、Jira 关联、复核、报告、迁移演练和接手人独立操作完成 |
| M4 内网试点与验收 | 第 4 月 | 正式知识导出责任/目录、机器人身份、角色和金标配置；真实版本纵向对比和竞品横向对比完成；验收报告形成 |

### 20.2 M0 任务建议

| ID | 工作包 | 主要产物 | 依赖 |
|---|---|---|---|
| M0-01 | 统一仓库与技术基线 | Python 3.12、FastAPI、uv、Alembic、ADR、CI skeleton；前端 pnpm workspace 独立管理 | 无 |
| M0-02 | contracts v1 | 状态枚举、Knowledge Export Manifest、Conversation/Message、API/Event/Agent/Formula/ScoreResult Schema、样例 JSON | 本详细设计 |
| M0-03 | Web shell、对话首屏与导航 | 深色控制台、`/chat` 默认路由、会话历史、任务/复核/报告/知识/图谱路由 | contracts |
| M0-04 | PreCapture Demo 数据 | 正常/异常/数据不足样例 | contracts |
| M0-05 | Capture Demo 数据 | 正常/异常/数据不足样例 | contracts |
| M0-06 | 对话驱动 Demo 全流程 | 对话发起、文件提交、创建、进度、证据、公式评分、复核和报告入口 | Web + 样例 |
| M0-07 | Harness spike | 一次知识 Tool、多轮事件、预算、结构输出 | knowledge_core |
| M0-08 | 飞书通道契约 | 权限/事件清单、内部 DTO、卡片样例 | 管理员可选项确认 |
| M0-09 | 对比/Jira/模板契约 | Comparison、VisualizationSpec、JiraIssue、IssueEvidenceLink、ReportTemplate fixtures | contracts |
| M0-10 | FastGPT 行为参考与 Python 重实现 POC | 固定源 commit、来源映射、Python workflow/agent/retrieval 最小实现、无外部 FastGPT 运行依赖 | ADR-0014、contracts |
| M0-11 | 外部 Provider 契约与服务申请 | Parser/Chunking/Model Provider Schema、FakeProvider、密级路由、凭据别名、API 服务申请清单 | ADR-0015、平台/安全确认 |

M0 禁止把 mock service 写入长期 domain。Mock 实现必须与真实 API 共用 contracts，并能按环境切换。

### 20.3 M1 任务建议

- 冻结现有隐藏知识工程的 JSON 契约、fixture 和检索回归；建立 `knowledge_core` 等 Python 包并保持行为对照测试通过；
- 增加可配置 StoragePaths、migration 和业务数据库；
- 建来源台账、Source Artifact、权限 scope、候选发布和 Release 状态机；
- 冻结飞书本地导出批次目录和 manifest，完成路径、MIME、哈希、来源、密级和重复性校验；
- 实现 `ParserGateway`、`DocMindParserAdapter`、异步任务/结果固化和同一来源多格式 `source_bundle` 归并；XLSX/CSV 实验室结构化解析仍由领域适配器实现；
- 建来源复核周期、陈旧提醒和新导出版本差异流程，不实现个人 OAuth；
- 为 8 份资料登记权威级别、版本、密级、发布区和替代关系；
- 解析/人工录入 PreCapture、Capture 规则原子试点，包含公式原文、权威来源定位、机器表达式、变量、单位、分段、舍入和计算样例；
- 扩展检索 scope、rule-first、authority 和 conflict；
- 建 20 至 30 个真实问答评测集，达到基线；
- 建 GraphRelation 投影和五个视图的 V1 查询；
- 建 TestRun、上传、manifest 校验和文件存储；
- 建 Jira CSV/XLSX 字段映射、导入批次、JiraIssue 和候选 IssueEvidenceLink 数据模型；
- 使用当前真实测试用例/数据采集工作簿和 Jira 导出冻结页签角色、字段字典、TCID/KEP/KEI 映射及附件规则；
- 完成 Feishu WebSocket POC、用户绑定、单聊/群聊 @、文件候选提交；
- 完成 ModelGateway、AgentRunner、ToolRegistry、EventSink MVP。
- 完成 TranAI Model Profile、流式/工具调用/图片解析 POC；实际模型 ID 以公司平台确认为准，模型只用于回答和候选分析，不产生评分事实；
- 完成 `platform_workflow/platform_agent/platform_retrieval/platform_events` 的 Python 首批实现；验证节点调度、Agent Tool Loop、混合检索和 FastAPI SSE 事件均通过本项目契约，且不读取 FastGPT 数据库或调用 FastGPT 服务；
- 使用规则 PDF、DOCX、PPTX、真实 KEP XLSX 和扫描件完成 Document Mind POC，验证结构保留、表格/公式、页码/坐标、结果固化、稳定性和密级合规；
- 实现 `ChunkingGateway`、`OpenSearchChunkingAdapter`、8 MB 章节拆批、QPS 限流、Schema/定位校验和调用审计；不得让 Provider 直接写正式知识索引；
- 使用 20 至 30 个金标问题验证“Document Mind -> OpenSearch Split -> FTS”链路；Embedding/Rerank 保持关闭并分别记录未来候选基线；
- 建 `docs/third_party/fastgpt_source_map.yaml`、重实现变更记录和第三方合规清单。

M1 退出前使用一批真实飞书导出文件完成导入、发布、回退和全量重建演练，并通过 S2/S3 权限测试。

### 20.4 M2 任务建议

- 冻结实验室结果包 v1、页签角色和字段映射接口；
- 实现 `workbook_profile/sheet_role_resolve/lab_result_parse/field_map/test_case_map`；
- 实现测量值、样本、来源引用和数据质量模型，支持空载/长衰、多设备和竞品列；
- 实现 `metric_normalize/unit_convert/data_quality_validate`，阻断缺字段、错误单位、样本不足和环境不匹配；
- 建 MeasurementResult、DataQuality、Evidence API 和前端；
- 实现 PreCapture/Capture 实验室结果解释 Skill；
- 实现 KEI Explain Agent 和规则冲突处理；
- 实现受限公式 DSL、`rule_formula_resolve`、`score_calculate`、候选 ScoreResult 和公式代入展示；
- 完成飞书文件提交、任务创建、进度卡片、失败降级；
- 建开发金标候选集、误报/漏报表和首轮质量报告。

M2 的质量结论分解析/映射 Tool 层、评分计算层和 Agent 解释层统计。任何无法定位原始工作簿单元格或报告页的测量值不得进入评分；可选附件无法定位不影响已有结构化测量值，但必须披露证据限制。

### 20.5 M3 任务建议

- 实现显式工作流所有节点、持久队列、取消、重试和恢复；
- 将 Python 重实现的平台运行时接入业务 Workflow；完成平台层替换测试，确保领域服务不依赖 FastGPT 文件路径或运行进程；
- 实现 History Agent、Report Agent、Review/Report 状态机；
- 实现人工修正后的确定性复算、候选分/复核分版本链，以及报告中的公式来源和应用过程；
- 实现 ComparisonStudy/ComparisonRun、可比性矩阵、指标对齐、规则归一化、差值/排名和限制说明；
- 实现 VisualizationSpec、版本趋势/竞品柱状/热力/瀑布图及精确值表一致性校验；
- 实现 Jira 问题详情、附件解析、候选 Evidence 匹配和人工确认；
- 登记 HTML 参考报告并实现模板蒸馏、稳定 slot/字段映射、硬编码扫描、CSP/脚本隔离、Chart.js 依赖内网化、通用开发草稿降级和确定性渲染；
- 打通 Web 完整业务流和图谱双向跳转；
- 完成飞书复核卡片、报告状态和受控链接；
- 增加全链路审计、指标、告警和 runbook；
- 完成备份、恢复、导出、导入、索引重建脚本；
- 锁定依赖、配置模板、启动/停止/健康脚本；
- 在干净环境迁移演练，修复所有 P0/P1；
- 接手人独立执行启动、分析、复核、报告和恢复。

### 20.6 M4 任务建议

- 切换正式知识导出责任人、受控导入目录和来源清单；飞书业务入口切换正式机器人应用和白名单；
- 正式配置角色、scope、报告目录、保留和发布人；
- 使用独立专家建立冻结金标和验收阈值；
- 内网部署、持久化、备份、日志、网络和权限验证；
- 完成同产品至少两个真实版本的纵向对比和至少一个竞品的横向对比；
- 完成 HTML 模板的业务字段/准出口径批准、离线 HTML 与 PDF 快照、117/118 Jira 对账和真实版本报告验收；未批准时只验收通用开发草稿和模板验证预览；
- 运行检索、证据、解释、报告、权限和性能验收；
- 形成规则洞察样例、能力缺口和下一阶段计划。

### 20.7 关键路径

```text
contracts/state/data baseline
  -> repository + API skeleton
  -> LabResultPackage + real workbook/Jira samples
  -> deterministic parsing + mapping + quality checks
  -> scoring + KEI Explain
  -> Review + Report workflow
  -> migration rehearsal
  -> formal knowledge handoff + bot identity + roles/gold set
  -> intranet pilot
```

知识治理与 Web Demo 可并行；当前本地工作簿可启动结果接入 POC，但正式试点仍需业务确认页签/字段语义和至少两个可比较版本主体。内网试点受正式知识移交、机器人身份、角色和金标约束。

## 21. 风险、开放事项与设计余量

### 21.1 设计内已控制风险

- 新旧规则混用：权威策略、规则原子、scope 和冲突状态；
- AI 越权：显式工作流、Tool 白名单、服务端权限和人工关口；
- 知识构建污染线上：临时构建、验证和原子切换；
- 人工导出遗漏或陈旧：来源 manifest、责任人、复核周期、版本/哈希差异和陈旧提醒；
- 导出格式丢失结构：多格式 source bundle、DOCX/XLSX 结构解析、PDF 核对快照和关键规则人工校对；
- 数据库/基础设施故障：PostgreSQL 事务与 PITR、Redis 可重建队列、对象存储版本化和恢复演练；
- 飞书重复/越权：双层去重、绑定用户、服务端再次鉴权；
- 个人环境无法移交：配置化、逻辑 URI、迁移包和干净环境演练；
- Demo 冒充真实能力：环境标识、mock contracts 和单独验收；
- 图谱侧信道：服务端先裁剪再统计。

### 21.2 阶段依赖与责任项

| ID | 事项 | Owner 建议 | 截止 | 默认处理 |
|---|---|---|---|---|
| O-01 | Python 3.12 与 FastAPI/SQLAlchemy/psycopg/redis-py/对象存储 SDK 兼容 | 技术负责人 | M0-01 | 以最小 ASGI、数据库和 Provider 集成验证并用 ADR 固化版本 |
| O-02 | 主仓库是否提升现有隐藏工程并保留历史 | 技术负责人 | M0-01 | 提升为统一根仓库 |
| O-03 | 实验室正式结果交付格式、页签角色和字段字典 | 数据提供同事+场景负责人 | 已脱敏 | 以当前工作簿建立候选 mapping，未确认页签保持 candidate |
| O-04 | Pre/Capture 规则原子与用例映射 | 规则专家 | M1 退出 | 未确认内容留候选区 |
| O-05 | 正式知识导出责任人、受控目录和原文复核周期 | 知识负责人/安全 | M1 | 开发阶段由项目技术负责人代行，试点前必须移交 |
| O-06 | 正式模型 provider 与允许密级 | 平台/安全 | M1/M2 | FakeModel 或脱敏样例 |
| O-07 | 可选日志/截图/录屏附件的格式与保留策略 | 技术/安全 | M3 前 | 不进入首期必经节点，不阻断主流程 |
| O-08 | 正式角色和验收金标 | 接手团队 | M4 前 | 开发候选集不作正式验收 |
| O-09 | 报告目录、权限和保留 | 质量负责人 | 已脱敏 | 只保留草稿/本地受控版本 |
| O-10 | PostgreSQL/Redis/对象存储的企业部署、HA、备份和容量基线 | 技术负责人/运维 | M0/M1 | 开发环境单节点，试点前完成生产 profile 和恢复演练 |
| O-11 | HTML 模板负责人/批准人、字段字典、必填章节、统计排除口径、GO/NO GO 规则和 HTML/PDF 输出要求 | 产品/测试/项目负责人 | 已脱敏，最迟 M4 试点前 | 原文件已收到；保持 received_reference，使用 generic-comparison-draft 或验证预览 |
| O-12 | Jira 导出字段、附件目录规则和问题-Evidence 确认人 | Jira 管理员/测试负责人 | M2 前 | 使用版本化映射；缺失字段保留 unknown，不猜测 |
| O-13 | 纵向/竞品对比的环境分桶、样本量和可比性口径 | 场景负责人/规则专家 | M2 前 | 严格模式：字段不一致即不参与排名 |
| O-14 | Document Mind/OpenSearch/对话模型候选账号、Region、Endpoint、配额、RAM/API Key 和合同安全条款 | 平台/安全/采购 | M1 POC 前 | FakeProvider + 脱敏 fixture；禁止真实 S2/S3 外发 |
| O-15 | Document Mind 非杭州 Region 私网、数据不训练、删除保证、SLA 与结果保留政策书面确认 | 平台/安全/阿里云支持 | 内网试点前 | 只允许杭州同 Region OSS 内网或保持本地导入，不扩大密级 |
| O-16 | GPT-5.6 中转站运营主体、上游授权、模型真实性证据、DPA、子处理方、Region、保留/删除/不训练和事故通知 | 平台/安全/采购/法务 | 任何真实业务数据调用前 | 仅脱敏 POC；S2/S3 强制跳过中转，使用下一已批准官方通道 |

### 21.3 企业数据库扩展触发建议

PostgreSQL、Redis 和对象存储从企业版第一天纳入契约，但按容量和可用性逐步启用高阶能力：

- PostgreSQL：先单主库 + PITR；出现读负载或报表查询影响事务时增加只读副本；出现跨可用区故障要求时启用托管 HA；
- Redis：先单节点/哨兵 profile；出现多 Worker 跨主机、Streams pending 增长或限流/缓存需求时启用哨兵或集群；Redis 故障不得丢失业务状态；
- 对象存储：先单桶分区和版本化；文件规模、合规或恢复目标提高时启用跨区域复制和生命周期策略；
- PostgreSQL 仍是唯一业务事实源，不以 Redis 或对象存储事件替代事务记录；
- 所有扩展先测量连接池、锁等待、P95、队列积压、复制延迟、RPO/RTO，再执行容量升级，不提前维护双写链路。

## 22. 附录

### 22.1 核心枚举

```text
Classification: S1 | S2 | S3 | S4
ScenarioStage: pre_capture | capture
PublicationZone: official_rule | controlled_reference | case_evidence | candidate_quarantine | evaluation_gold
SheetRole: test_case_definition | measurement_result | competitor_result | historical_result | deprecated | candidate | ignored
MeasurementValidity: valid | invalid | missing | disputed | not_applicable
DataQualityStatus: pass | warn | block
RiskLevel: low | medium | high
Severity: blocker | critical | major | minor | info
ReviewDecision: accepted | corrected | rejected | insufficient_data
ReportStatus: draft | pending_review | returned | approved | published | revoked | archived | void
ComparisonType: vertical_version | horizontal_competitor | mixed
ComparisonRole: baseline | candidate | competitor
ComparabilityStatus: pass | warn | fail | not_available
NormalizationStatus: not_required | calculated | unavailable | invalidated
IssueEvidenceLinkStatus: candidate | confirmed | rejected | revoked
TemplateValidationStatus: draft | valid | approved | invalid | retired
```

枚举在 Python `contracts` 包单点定义；数据库 CHECK、API Schema、前端显示和测试从同一源派生或同步校验。

### 22.2 初始 ADR 清单

1. ADR-0001：Python/FastAPI/uv 技术基线（前端 React/pnpm 独立）；
2. ADR-0002：现有知识工程并入统一 workspace；
3. ADR-0003：PostgreSQL 业务库与知识库双逻辑数据库/Schema；
4. ADR-0004：PostgreSQL 任务事实表、outbox 与 Redis Streams 唤醒；
5. ADR-0005：Agent Harness 最小运行时和工具权限；
6. ADR-0006：LocalStorage 逻辑 URI 与内网存储适配；
7. ADR-0007：受控本地知识导入与飞书机器人通道分离；
8. ADR-0008：FTS 必选、向量可选和规则优先检索；
9. ADR-0009：知识图谱作为投影而非事实库。
10. ADR-0010：单 TestRun WorkflowRun 与跨 TestRun ComparisonRun 分离；
11. ADR-0011：VisualizationSpec 声明式图表与 datasetHash 一致性；
12. ADR-0012：业务报告模板注册、字段映射和确定性渲染；
13. ADR-0013：Jira 本地导入优先、只读 API 可选增强和人工确认关联；
14. ADR-0014：FastGPT 行为参考的 Python 重实现、适配器隔离和来源记录。
15. ADR-0015：Document Mind 主解析、OpenSearch 主切片、候选 API 默认关闭及 Provider 安全门禁。

### 22.3 首批 contract fixture

```text
tests/fixtures/contracts/
  knowledge-export-batch.valid.json
  knowledge-export-batch.invalid-hash.json
  test-run.pre-capture.normal.json
  test-run.pre-capture.anomaly.json
  test-run.pre-capture.insufficient.json
  test-run.capture.normal.json
  test-run.capture.anomaly.json
  test-run.capture.insufficient.json
  lab-result-package.current-workbook.valid.json
  lab-sheet-role.deprecated-excluded.json
  lab-measurement.unit-conflict.json
  lab-measurement.sample-insufficient.json
  lab-source-score.recompute-mismatch.json
  agent-output.valid.json
  agent-output.invalid-reference.json
  workflow-events.jsonl
  report-facts.valid.json
  comparison-study.vertical.valid.json
  comparison-study.competitor.incomparable.json
  comparison-result.normalized.valid.json
  visualization-spec.grouped-bar.valid.json
  jira-import-batch.valid.json
  issue-evidence-link.candidate.json
  report-template.generic-development.json
  report-template.cn7c-html.received-reference.json
  report-template.cn7c-html.mapping-draft.json
  report-template.cn7c-html.external-script-rejected.json
  report-template.cn7c-html.hardcoded-fact-rejected.json
  report-template.cn7c-html.jira-count-reconciliation.json
  report-template.unresolved-placeholder.json
  feishu-message.p2p.json
  feishu-message.group-at.json
  feishu-card-action.review.json
```

### 22.4 第一批 Codex 任务顺序

本正式稿生效后依次创建：

1. `TASK-001` 建立 Python/FastAPI 根工程并冻结现有知识工程行为基线；
2. `TASK-002` 建 Pydantic contracts 包和状态机单元测试；
3. `TASK-003` 建 PostgreSQL migration、租户基线与 repository skeleton；
4. `TASK-004` 建 FastAPI API skeleton、依赖注入、错误模型和 OpenAPI；
5. `TASK-005` 建深色 Web shell、对话首屏、Conversation/Message contracts 与 Demo 流程；
6. `TASK-006` 建 TestRun/LabResultPackage/Upload/Manifest 纵向切片；
7. `TASK-007` 建 Knowledge Governance 数据模型和 source ledger；
8. `TASK-008` 建飞书本地导出 manifest、受控导入流程及 Markdown/DOCX/PDF/XLSX/CSV 解析器；
9. `TASK-009` 扩展 rule-first 检索、authority/scope/conflict 和公式来源查询；
10. `TASK-010` 建 Agent Harness spike 和事件台账；
11. `TASK-011` 建飞书机器人业务通道 POC；
12. `TASK-012` 建工作簿画像、页签角色、字段映射、MeasurementResult 和数据质量纵向切片；
13. `TASK-013` 建受限公式 DSL、确定性评分计算器、ScoreResult 和公式应用契约；
14. `TASK-014` 建 Jira 导入、JiraIssue、附件和 IssueEvidenceLink 纵向切片；
15. `TASK-015` 建 ComparisonStudy/ComparisonRun、可比性和归一化计算纵向切片；
16. `TASK-016` 建回答内 VisualizationSpec、精确值表和图表一致性校验；
17. `TASK-017` 登记 CN7c HTML 参考报告，建设模板蒸馏、DOM slot 映射、依赖内网化、安全/离线渲染、事实对账、通用开发模板降级和批准门禁。
18. `TASK-018` 建 Parser/Chunking Provider contracts、DocMind/OpenSearch Adapter、FakeProvider、异步固化、限流重试和外部 API 金标 POC。

任务 1 至 4 是主干基线；任务 5 可在 contracts 稳定后并行；任务 6 至 13 按实际人员和阶段门禁展开。`TASK-012` 使用当前本地工作簿作为 fixture，但页签/字段 mapping 必须经过业务确认；`TASK-013` 依赖规则专家确认至少一条可计算公式及其权威来源和计算样例。

### 22.5 正式稿维护规则

- 实现发现详细设计不可行时，先记录差异和证据，再通过 ADR/设计修订解决；
- 每个里程碑结束更新“已实现/部分实现/未实现”，不直接删除原设计；
- 冻结范围、规则、状态、权限、验收或部署形态变化时升级详细设计版本；
- 小型实现差异记录在 ADR 和任务中，下一次正式修订归并；
- 文档中的日期、负责人和当前版本必须与发布台账一致。

## 23. 2026-08-03 方案修订：公司服务与 Cursor 基线

本节为 v1.5 修订，优先级高于本文此前将 Document Mind/OpenSearch 作为通用知识主链路的表述。

### 23.1 知识服务选型

公司“研测 AI 知识库建设服务”作为通用知识文档的主检索服务。项目通过 `CompanyKnowledgeGateway` 调用公司统一知识查询 API，由公司平台负责飞书文档同步、解析、Embedding、ES 全文/向量索引和检索编排。项目 PostgreSQL 仍是评分事实、规则原子、Evidence、权限快照、来源哈希、审批和审计的唯一事实源，不把公司知识库索引当作评分事实库。

公司知识库接入必须保存 `agent_id`、知识空间、文档 ID、文档版本/更新时间、来源 URL 或 URI、权限范围、命中片段和证据定位。飞书页面只处理当前页面、不自动处理子页面的限制必须在导入清单中显式登记；子页面需单独登记或导出。知识库只返回候选证据，经过来源、密级、版本和人工发布校验后才能进入正式知识版本。

`CompanyKnowledgeGateway` 的地址、鉴权、请求体、返回 Schema 和证据定位字段以平台最终接口契约为准；未拿到契约前使用 `FakeProvider`，不得猜测接口或发送真实 S2/S3 数据。若公司服务不支持本地 PDF/DOCX/XLSX/PPTX、精确页码/表格定位或项目所需版本治理，则启用项目侧 `ParserGateway`/`ChunkingGateway` 作为特定格式和降级链路。

### 23.2 Document Mind/OpenSearch 的新定位

Document Mind 和 OpenSearch 文档切片 API 保留为特定格式解析、切片质量对比和公司知识库不可覆盖场景的候选/降级 Provider，不再作为通用知识主方案。其结果必须先固化为候选解析/切片版本，经过定位完整性、权限、来源哈希和金标评测后才能使用；不得直接写入正式知识索引或评分事实。

### 23.3 TranAI Web 对话模型

Web 对话和 Agent 的 `ModelGateway` 首选接入公司 TranAI OpenAI 兼容接口：`/tranai-proxy/v1/chat/completions`。FastAPI 服务端注入 `Authorization: Bearer <API_KEY>`、`x-user-no`、`x-user-name` 和 `x-user-dept-name`，前端只调用项目自身 API。适配器支持普通/流式响应、工具调用、图片解析和 Embeddings；实际模型 ID 以公司文档和配额确认为准，不在代码中写死未确认名称。

TranAI API 只用于业务运行时，不能作为 Cursor/Codex 的编程工具 Token。模型调用记录 provider、model_id、参数版本、用户身份、数据密级、Token 用量、耗时和错误码；模型输出必须经过 Schema、证据和规则校验，不能直接产生正式分数或发布报告。部署前确认内网 DNS、网络白名单、API Key 保管和模型数据保留/删除策略。

### 23.4 开发工具调整

Cursor 使用公司报销或企业账号，负责主要编码、调试、测试和文档实现；Codex 负责设计审查、任务拆解、质量门禁和阶段结论。项目不申请 Claude API Token，也不把 TranAI Key 配置到 Cursor。所有代码任务仍须遵循契约驱动、最小变更、测试和审查流程。

### 23.5 首月与第一周调整

第一周新增三项门禁：确认 Dify Workspace/唯一 Dataset/Agent API 契约；确认 TranAI 可用模型、配额和网络路径，用于 FastAPI 自然语言意图解析；完成 Cursor 企业账号/报销开通。Web Demo 使用 Dify `basic_qa` Agent 和 TranAI `ModelGateway` 的脱敏 POC，明确标记模拟或 POC 状态。

第一个月的知识底座目标调整为：完成 Dify 唯一 Dataset、`basic_qa` Agent 和 20-30 条人工金标问答；建立 Dify 文档到项目 Evidence 的映射与权限校验；完成 TranAI 意图解析、Dify 流式对话和错误重试 POC；完成其他 Dify Agent 的 ID、输入输出契约和配置登记。未满足数据保留、删除、权限和定位要求前，不接入真实 S2/S3。

## 24. 2026-08-03 Dify 知识库与 Agent 首阶段接入修订

本章是对前述知识服务和 Agent Runtime 表述的增量修订，优先级高于第 23.1 至 23.5 节中关于首阶段通用知识服务的安排。它不改变 `LabResultPackage`、`TestRun`、`MeasurementResult`、`ScoreResult`、`WorkflowRun`、`Review` 和 `Report` 的领域含义，也不改变“确定性工具负责解析、映射、计算，Agent 负责解释和提出候选”的边界。

### 24.1 平台资产边界

首阶段 Dify 只建立一个 Dataset，作为项目对外问答使用的唯一知识库。所有首阶段 Dify Agent 共用该 Dataset，不按 Agent 重复复制知识：

| Dify 资产 | 稳定标识 | 职责 | 首阶段状态 |
|---|---|---|---|
| 唯一 Dataset | `dify_dataset_id` | 规则、用例、人工清洗结果、已确认结论和引用信息的检索 | 手动创建和发布 |
| 基础问答 Agent | `basic_qa` / `dify_app_id` | 规则、用例、已发布结果和资料状态问答 | 第一周实现 |
| KEI 解释 Agent | `kei_explain` / `dify_app_id` | 解释已确认 KEI 测量、规则和证据 | 设计并预留 |
| 对比洞察 Agent | `comparison_insight` / `dify_app_id` | 解释已计算版本/竞品差异 | 设计并预留 |
| Jira 分析 Agent | `jira_analysis` / `dify_app_id` | 生成历史问题、责任域和 Evidence 候选 | 设计并预留 |
| 报告/规则洞察 Agent | `report_draft` / `rule_insight` | 生成报告草稿或规则优化候选 | 设计并预留 |

`dify_dataset_id`、各 Agent 的 `dify_app_id`、知识发布批次和版本必须进入项目配置和运行台账。API Key 只保存在 FastAPI 服务端，前端和飞书端不得直接调用 Dify。

### 24.2 第一周实现范围

第一周 Demo 采用以下受控流程：

```text
人工选择受控资料
  -> 人工清洗、整理和去除冲突内容
  -> 人工计算需要展示的结果
  -> 按知识条目模板登记来源、版本和权限
  -> 手动上传并发布到唯一 Dify Dataset
  -> 配置 basic_qa Agent
  -> Web 通过 FastAPI 调用 Dify API
```

第一周不实现以下能力：自动 XLSX/CSV 解析、自动页签识别、自动字段映射、自动评分、自动知识同步、多个 Agent 的生产路由、完整 WorkflowRun 状态机和自动报告发布。上述能力仍保留在后续任务和既有契约中，不从设计中删除。

基础问答 Agent 的最小要求：

- 只回答唯一 Dataset 中能够检索到的内容；
- 返回知识条目的来源文件、页签/单元格或页码、规则版本和适用范围；
- 资料缺失、版本冲突或无法定位来源时明确返回“资料不足/待确认”；
- 不自行补充 SAB 阈值、计算正式分数或把候选结论写成已批准事实；
- 返回 `knowledge_version`、引用列表和 Dify `conversation_id/message_id`，便于审计。

### 24.3 FastAPI 解析与 Agent 路由契约

FastAPI 是业务 API 和网关，不负责凭自身能力理解自然语言。自然语言解析通过现有 `ModelGateway` 调用批准的大模型，模型只输出结构化 `ParsedQuery`；FastAPI 负责鉴权、Schema 校验、路由和调用 Dify。

```text
Web/飞书自然语言
  -> POST /api/v1/conversations/messages
  -> FastAPI 鉴权、租户/用户/会话识别
  -> ModelGateway.extract_intent
  -> ParsedQuery Pydantic 校验
  -> AgentRouter 根据 agent_key 选择 Dify Agent
  -> Dify API 调用唯一 Dataset
  -> DifyResponse Schema、引用和权限校验
  -> Web/飞书统一响应
```

首阶段结构化契约示例：

```json
{
  "agent_key": "basic_qa",
  "intent": "knowledge_question",
  "query": "CN7C 的 PreCapture_KEP_01_KEI_01 测了 600ms，得分多少？",
  "entities": {
    "product": "CN7C",
    "case_id": "PreCapture_KEP_01_KEI_01",
    "metric": "冷启动黑屏时延",
    "value": 600,
    "unit": "ms"
  },
  "knowledge_version": "V1.1",
  "conversation_id": null
}
```

后续 Agent 路由只扩展 `agent_key` 和对应输入契约，不改变 Web/飞书入口：

| `agent_key` | 后续调用条件 | Dify 输入来源 |
|---|---|---|
| `basic_qa` | 规则、用例、已发布知识问答 | 用户问题 + 唯一 Dataset |
| `kei_explain` | 已有 MeasurementResult/ScoreResult 需要解释 | `workflow_run_id`、结果摘要、证据范围 + Dataset |
| `comparison_insight` | 已有 ComparisonResult 需要解释 | `comparison_run_id`、已计算差异、可比性结果 + Dataset |
| `jira_analysis` | 需要历史问题或责任域候选 | Jira 范围、Evidence 范围 + Dataset |
| `report_draft` | 已有复核状态允许生成草稿 | ScoreResult、ComparisonResult、Finding、Review + Dataset |

### 24.4 知识条目和人工发布

第一周人工清洗后的知识条目至少包含：

```text
knowledge_id
knowledge_type
title
content
source_file
source_locator
rule_version
product/version/scenario
kep_code/kei_code（如适用）
data_status: confirmed | candidate | insufficient
security_level
approved_by
published_at
source_hash
```

测试结果、分数和结论可以人工写入 Dataset，但必须区分 `confirmed`、`candidate` 和 `insufficient`。Dify 的检索结果不是项目评分事实库；正式业务数据库和后续自动化导入完成前，人工发布条目是 Demo 的受控事实来源。

### 24.5 后续自动化接回现有设计

后续自动化不另建一套系统，而是逐步替换第一周的人工步骤：

```text
人工清洗/计算/发布
  -> 自动生成标准知识条目并人工审核
  -> 自动解析 LabResultPackage 并生成 MeasurementResult
  -> 确定性评分工具生成 ScoreResult
  -> Agent 读取结果引用并解释
  -> Review/Report 沿用现有状态机
```

因此第一周 Demo 的 `ParsedQuery`、`AgentRouter`、`knowledge_id`、`source_locator`、`knowledge_version` 和 Dify 运行映射必须先进入 Pydantic contracts 和审计模型，不能只写在前端临时逻辑中。

### 24.6 任务调整

在第 22.4 节任务顺序中增加并前置：

1. `TASK-005A` 登记唯一 Dify Dataset、Agent ID、知识条目模板和人工发布清单；
2. `TASK-005B` 完成 `basic_qa` Dify Agent、20-30 条人工金标问答和引用/资料不足验收；
3. `TASK-005C` 完成 FastAPI `ParsedQuery`、`AgentRouter`、Dify Gateway 和运行映射；
4. 原 `TASK-010` Agent Harness spike 调整为 Dify Gateway/Agent 路由 POC；
5. 原 `TASK-012`、`TASK-013` 保持不变，后续仍负责真实结果接入和确定性评分。

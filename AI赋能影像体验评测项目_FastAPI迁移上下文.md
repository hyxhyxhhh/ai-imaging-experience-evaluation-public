# FastAPI 迁移上下文

记录日期：2026-07-31；完成日期：2026-08-03
状态：已完成

## 命名规范化补充（2026-08-03）

- 中文项目文档保持中文文件名，并统一补齐用途和版本号；代码、目录和临时工具继续采用英文规范命名。
- 知识参考工程和临时目录已统一命名为 `knowledge_research`、`tmp` 和 `tmp_score_review`。
- `data/controlled_sources/` 下的外部原始资料文件没有改名，以保留来源、哈希和审计可追溯性；项目级分类目录已统一为 `snake_case`。
- 根目录新增 `README.md`，说明现行文档入口和命名规则。

## 用户决定

- 后端统一采用 FastAPI/Python。
- 前端继续采用 React + TypeScript。
- 公司研测 AI 知识库建设服务作为通用知识主检索；Document Mind/OpenSearch 调整为特定格式、质量对比和降级候选。
- Web 对话首选公司 TranAI OpenAI 兼容 API；实际模型 ID 以公司文档和配额确认为准。
- Cursor 企业账号/报销额度作为主要开发工具；不申请 Claude API Token。
- FastGPT 只作为工作流、Agent Loop、Query Extension、混合召回和 Rerank 的行为参考；Python 重新实现，不运行 FastGPT 服务、不依赖其数据库/API。

## 已完成修改

### 正式详细设计

文件：`AI赋能影像体验评测项目_详细设计_正式稿_v1.4.md`

- 文档版本更新为 v1.4。
- 技术基线改为 Python 3.12、FastAPI、Uvicorn、Pydantic v2、SQLAlchemy 2、psycopg 3、Alembic、redis-py、httpx、uv。
- 生产事实库保持 PostgreSQL；Redis 只做 Streams/缓存/协调；SQLite 仅用于 fixture/离线回归；对象存储使用 S3 兼容接口。
- API 默认端口改为 `127.0.0.1:8000`。
- API Schema 事实源改为 Python Pydantic `contracts`，前端客户端从 FastAPI OpenAPI 生成。
- Worker、Scheduler、Agent Runtime、知识工程全部改为 Python 进程/包；明确 FastAPI `BackgroundTasks` 不应替代持久任务（该说明尚待补入正式稿）。
- 仓库结构改为 Python 包：`knowledge_core`、`knowledge_cli`、`knowledge_mcp`、`knowledge_skills`、`imaging_domain`、`platform_workflow`、`platform_agent`、`platform_retrieval`、`platform_events` 等。
- 现有 `knowledge_research` TypeScript 工程改为迁移期间只读参考；先冻结 JSON 契约、fixture、检索回归，再迁移到 Python。
- FastGPT 章节改写为“行为参考与 Python 重实现边界”，保留源 commit/文件范围/许可证/NOTICE 等合规要求。
- Document Mind SDK/调用说明改为 Python `httpx` 或审核通过的 Python SDK；OpenSearch 切片说明改为 `httpx.AsyncClient`。
- 本地开发命令改为 `uv sync --frozen`、`uv run alembic upgrade head`、`uv run uvicorn ... --port 8000`、`uv run pytest`、`python -m knowledge_cli`；前端仍用 pnpm。
- 测试工具改为 pytest、pytest-asyncio、httpx ASGITransport/FastAPI TestClient、Ruff、mypy/Pyright、pip-audit。
- M0/M1、O-01、ADR-0001、ADR-0014、TASK-001/002/004 已按 FastAPI/Python 调整。

### 概要设计

文件：`AI赋能影像体验评测项目_概要设计_v1.7.md`

- API、Worker、Scheduler、Agent Runtime 改为 FastAPI/Python。
- 知识底座和图谱从 SQLite 表述改为 PostgreSQL FTS/pgvector 与 PostgreSQL 关系投影；SQLite 仅 fixture。
- 本地阶段改为 PostgreSQL/Redis/对象存储；试点从第一天使用 PostgreSQL。

### API 申请清单

文件：`AI赋能影像体验评测项目_API服务申请清单_v1.4.md`

- 文档版本更新为 v1.4；首期申请改为公司 TranAI、公司研测 AI 知识库和可选 Document Mind/OpenSearch，另申请 Cursor 企业账号/报销额度。
- Web 对话模型与开发工具账号分离，TranAI Key 只由 FastAPI 服务端注入。

### 2026-08-03 方案修订

- 正式稿新增第 23 章，覆盖公司知识库、TranAI、Cursor、首月/第一周门禁。
- 公司知识库接入必须记录 Agent/知识空间、文档版本、权限、来源哈希和证据定位；飞书页面不自动包含子页面，子页面需单独登记。
- 未确认公司知识库统一查询 API 的真实地址、鉴权、请求体和响应 Schema 前，只允许 FakeProvider/脱敏 POC。
- TranAI 服务地址为 `https://paas.example.com/tranai-proxy/v1/chat/completions`，服务端注入 `x-user-no`、`x-user-name`、`x-user-dept-name`。

## 完成结果

1. 正式稿 Python 包统一放在 `src/`，测试 fixture 放在 `tests/fixtures/`；`packages/` 只保留为 FastGPT 上游源码路径引用。
2. Business API/Worker 已明确禁止以 FastAPI `BackgroundTasks` 承载可恢复业务任务；持久任务使用 PostgreSQL `jobs`/outbox + Redis Streams + 独立 Worker。
3. 正式稿和概要设计的 Fastify、Node.js、TypeBox、Kysely、Vitest、decimal.js、3000 端口等旧技术栈检索结果为零。
4. 概要设计升级为 v1.7，所有 SQLite 表述均限定为 fixture/离线回归；生产事实库和图谱关系投影使用 PostgreSQL。
5. 旧稿 `AI赋能影像体验评测项目_详细设计_历史稿_v1.3.md` 已在顶部标记为历史废止稿，明确不得用于实施，并指向正式稿 v1.4。
6. 正式稿、概要设计、API 申请清单和本上下文的 Markdown 代码围栏均已检查为成对闭合。当前目录不是 Git 仓库，无法执行 `git diff`；本次只修改设计文档，未运行代码测试。

## 重要约束

- 不删除或伪造 FastGPT 的 Apache-2.0、NOTICE、版权和来源记录；第三方代码如翻译/改写，保留源 commit、文件范围、许可证和变更说明。
- 不把 FastGPT 作为服务依赖，不使用 MongoDB Schema，不调用 FastGPT API。
- GPT-5.6 中转在完成上游授权、数据处理、Region、删除/不训练、SLA 等审查前仅限脱敏 POC，不处理 S2/S3。

## 2026-08-03 Dify 首阶段接入补充

根据首阶段实现决策，Dify 作为项目的唯一知识库和 Agent 承载平台：

- 只维护一个 Dify Dataset，所有项目 Agent 共用；
- 第一周人工清洗、人工计算、人工审核、人工发布知识，不实现自动 XLSX 解析和自动评分；
- 第一周只交付 `basic_qa` Agent Demo，其他 Agent 只完成 ID、输入输出契约和配置登记；
- FastAPI 负责鉴权、会话、自然语言解析调用、Agent 路由、Dify API 调用、引用校验和 Web/飞书响应转换；
- 自然语言解析通过 `ModelGateway` 调用批准的大模型，输出 Pydantic `ParsedQuery`，不允许模型直接查询数据库或生成正式分数；
- `AgentRouter` 预留 `basic_qa`、`kei_explain`、`comparison_insight`、`jira_analysis`、`report_draft` 等 `agent_key`，第一周只启用 `basic_qa`；
- 后续 LabResultPackage、MeasurementResult、ScoreResult、Review 和 Report 仍按正式设计实现，逐步替换人工知识条目和人工计算结果。

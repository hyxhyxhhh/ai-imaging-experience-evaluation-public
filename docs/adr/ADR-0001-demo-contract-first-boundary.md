# ADR-0001 Demo contract-first 与 FakeProvider 边界

状态：accepted-for-demo
日期：2026-08-04
适用任务：TASK-DEMO-001

## 决定

第一周 Web Demo 使用 Pydantic v2 作为服务端契约事实源，FastAPI 只装配 `basic_qa`。`ModelGateway`、`DifyGateway` 和 `AgentRouter` 先冻结稳定接口；默认实现为不产生网络请求的 FakeProvider。真实 `TranAIModelAdapter` 和 `DifyApiAdapter` 仅提供明确的未配置占位，在获得真实接口文档、凭据、响应样例和安全批准前不猜测路径或协议。

会话使用接口隔离的 InMemoryRepository，只服务本地演示，进程重启后清空。此决定不改变 PostgreSQL 是唯一正式业务事实库的上位设计，也不把 Demo 数据升级为正式知识。

独立 Review 后补充以下硬边界：模型只决定 `agentKey/intent/entities`，`query/conversationId/knowledgeVersion` 由服务端重新绑定；Provider 回答必须匹配服务端知识版本、trace、路由 Provider 和 Demo 模式，Citation 必须逐字段解析到版本化 Fake fixture 注册表并符合回答状态允许的数据状态。

前端公共 DTO 由 FastAPI OpenAPI 生成。仓库跟踪 OpenAPI 快照和生成的 TypeScript schema；后端 pytest 与前端 `contracts:check` 分别阻止 Pydantic→OpenAPI 和 OpenAPI→TypeScript 漂移。

## 质量与回滚

类型检查锁定为 mypy strict。Fake 路径必须通过契约、API、前端和 Playwright 测试，并有零 HTTP/DNS 测试。回滚只需回退 TASK-DEMO-001 实现提交，不涉及数据库、远程服务或外部部署。

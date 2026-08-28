# ADR-0005 正式 API composition、local_mvp profile 与可恢复消息命令

状态：accepted
日期：2026-08-06

## 背景

legacy Web Demo 已验证 Fake/Dify 基础问答和受控编排契约，但其 FastAPI app、进程内 repository、同步消息返回和 Demo 身份不能作为正式业务 API。TASK-003 已提供 PostgreSQL Conversation/Message、Job、outbox、权限 scope 和 UnitOfWork 基线。TASK-004 需要在不破坏回滚路径、不提前实现评分业务的前提下，把正式 API 接到持久化事实与可恢复命令。

## 决策

1. 保留两个明确 app target：legacy app 继续承载已验收 Demo 回归；formal MVP app 是后续 TASK-005 唯一允许依赖的 OpenAPI 事实源。模块 import 默认不建立数据库连接。
2. `local_mvp` 是显式 profile，只允许绑定 loopback。Bearer 只证明本机客户端获准使用该 profile；tenant、user、role 和 scope 由服务端配置及数据库授权解析，客户端不得提交或覆盖。
3. startup 只读检查数据库连通性、Alembic revision=head、trusted principal、Provider/知识配置；不执行 migration、bootstrap、seed 或 DDL。bootstrap 是独立、幂等、可审计命令。
4. formal 消息提交返回 202。第一事务原子保存 user Message、Job 和公开 outbox；Provider 调用在事务外；第二事务只在输出通过 Pydantic、权限和公开文本校验后保存 assistant Message、公开事件并 finish Job。
5. 本地 dispatcher 由 app lifespan 显式启动、停止并在重启后恢复 queued/expired Job；不使用 FastAPI `BackgroundTasks`。它使用 PostgreSQL lease duration、worker/token/attempt fencing，未来可无缝拆成独立 Worker。
6. 客户端 Idempotency-Key 先与 tenant/命令类型形成内部 key；同 key 同规范请求返回首次 job/message 引用，同 key 异请求冲突。user/assistant/event ID 从 command/job 稳定派生，防止进程重试复制事实。
7. TASK-004 使用现有 `outbox_events` 保存 Conversation command 的公开事件并提供有限 SSE replay；只输出白名单业务摘要。它不是完整 Workflow event store，不保存 prompt、思维过程、Provider raw、SQL、密钥或受限正文。
8. 当前九表无法承载正式 Citation/Evidence 详情和业务结果快照。formal 本地 Gateway 不声称 Dataset 命中、不产生正式分数；后续具备正式持久化契约后才能返回对应 provenance/resultRef。
9. OpenAPI 从 formal app 的 schema composition 生成，声明 Bearer、Idempotency-Key、Last-Event-ID、202、SSE 和统一错误。legacy DTO 只通过清晰标注的兼容 Schema 保留生成类型，不可被 formal route 隐式接受。
10. 七项 Dify Tool API 保留独立 Bearer 和非浏览器 Origin 边界；local MVP Bearer 不复用 Dify App Key 或 Tool token。
11. `outbox_events` 的公开重放路径由 revision `0002_task004_public_event_replay` 增加 `(tenant_id, aggregate_type, aggregate_id, created_at, id)` 索引；本 revision 不新增业务表或把 outbox 扩张为通用事件存储。
12. Windows 的正式本地启动脚本显式选择 Selector event loop，并让 Uvicorn 尊重该策略；psycopg AsyncEngine 不在 Proactor event loop 上运行。该约束属于本地 Windows profile，不写入领域或 API 契约。
13. 本任务的零网络 Gateway 只返回不声称知识命中、引用或评分的受控一般回答，用于验证可恢复命令路径。它不是正式知识 Provider；后续接入实际检索前，`retrievalStatus` 必须保持 `not_connected`。
14. trusted principal 不作为长期授权缓存。每个受保护 HTTP 请求、dispatcher 领取前、处理前和写入助手结果前均重新从 PostgreSQL 解析 active tenant/user/grant/role/scope；readiness 或解析失败必须清空旧 principal。
15. Job 的最大尝试次数不是“停止领取但保持 running”。dispatcher 每轮先用 PostgreSQL `clock_timestamp()` 原子把租约过期且 `attempt >= max_attempts` 的 Job 转为 `dead`、清除 lease/fencing 字段并写固定脱敏错误码；安全可解析的 Conversation command 在同一事务写公开失败事件，非法 payload 不得阻止 Job 终态。
16. 幂等重放先执行 tenant/owner/scope 可见性检查，再识别已有请求；精确重放不受会话后来归档影响。只有真正的新命令才要求 Conversation 为 active，同 key 异请求仍冲突。
17. 未注入 Engine 的 formal composition 只保存脱敏 settings；AsyncEngine、Session factory、UnitOfWork 和 service 仅在 lifespan `start()` 中构造，`stop()` 释放自有 Engine。测试注入 Engine 的路径仍由调用方管理生命周期。
18. formal dispatcher 的合法命令领取与耗尽扫描必须在 PostgreSQL 原子选择/更新条件中绑定当前 `ownerUserId`；同租户的另一 principal 不得先领取后在 Python 层失败。Job payload 缺少合法 owner、owner UUID 不存在于当前 tenant 时，由独立 tenant 级隔离语句直接置为 `dead/COMMAND_OWNER_INVALID`，且不写 Conversation 事件；具备 owner 的失败命令，无论来自即时 `_fail_claim` 还是 max-attempt exhausted sweep，都仅在数据库再次确认 Conversation 属于当前 principal/scope 后写公开失败事件。

## 正式知识状态

- `authorityStatus=department_approved` 表示当前唯一 Dataset 的资料已获部门审批。
- `preparationStatus` 与 `retrievalStatus` 独立表达结构化准备和检索可用性；审批不自动把无定位命中升级成正式引用。
- formal 产品契约不使用 `unverified`、Demo/Fake 测试标签。实际问答没有受控 Citation 时只能返回未找到/不足，不得声称使用 Dataset 或生成正式分数。

## 影响

- `apps/api/main.py` 只保留 composition/re-export；legacy 逻辑移入独立模块，formal routers/application services 独立组织。
- PostgreSQL 是 formal 会话、消息、Job 和事件的唯一事实源；现有 InMemory 只服务 legacy 回滚。
- TASK-005 必须使用 formal OpenAPI 和 202/command/events 语义，不能继续依赖 legacy 同步回答 DTO。
- 内网部署前必须用真实认证替换 local principal，并将 dispatcher 拆分或按部署拓扑明确单实例/多实例策略。

## 被否决的替代方案

- 直接把 legacy `create_app` 改成 PostgreSQL：会破坏已验收回归并混淆 Demo/formal DTO。
- 在 HTTP 请求数据库事务中调用 Provider：长事务、锁和不可恢复副作用不可接受。
- 用 `BackgroundTasks` 生成回答：进程退出后没有可靠恢复语义。
- 在启动时自动 migration/bootstrap：混淆部署权限并产生隐式写入。
- 用进程内 Citation/result repository 补齐正式 API：重启丢失且无法审计。

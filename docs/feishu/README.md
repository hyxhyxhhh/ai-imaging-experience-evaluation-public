# TASK-011A 飞书通道契约说明

本目录只描述企业自建应用长连接在飞书官方 SDK 完成鉴权和传输解密后的事件边界。适配器通过可注入 marshaller 把官方 SDK typed object 规范化为安全 DTO；真实接线将传入 `lambda data: json.loads(lark.JSON.marshal(data))`，离线 Fake 则只递归读取普通 SDK 属性对象的非私有、非空公开字段。两者都再交给严格领域契约；官方 `header.token`、消息 `update_time`/`thread_id`/`user_agent`/`lark_agent_context` 与 mention `mentioned_type` 不进入领域 DTO、日志、审计或 Schema。未知非空公开字段 fail closed。首轮实现没有 HTTP webhook，因此不新增 webhook OpenAPI，不实现 Verification Token 或 Encrypt Key 的验签解密，也不读取真实凭据。

`contracts/` 中 JSON Schema 由 `uv run python scripts/export_feishu_contracts.py` 确定性生成：

- `message-receive-v2`：飞书 v2.0 `im.message.receive_v1` 文本事件；
- `identity-key`：只能用于服务端映射的 `app_id/tenant_key/open_id/chat_id/chat_type`；
- `callback-ack`：3 秒回调预算内的接收、重放、忽略、拒绝或重试结果；
- `ingress-audit`：不保存原始 payload 和消息正文的脱敏审计；
- `public-card-projection`：异步公开卡片投影字段；第 3 轮代码已具备受控官方 reply/patch runtime，当前仍只有离线证据，未真实发送卡片；
- `card-delivery-audit`：异步卡片投递的脱敏尝试审计；
- `ag23-run-resolution`：只允许服务端授权候选产生唯一运行绑定，零/多候选必须澄清。

正式 Web OpenAPI 未改变。飞书适配器直接复用既有 formal Conversation/Command 与 PostgreSQL 事实，不提供第二套会话、评分或结果接口。

## 入站运行边界

- app audience 默认是 `mapped_only`，既有 app 不会自动扩大。显式 identity 必须连同 active tenant/user、当前有效 active S1 scope、当前有效 active UserRole 与 active Role 在每条消息上重新验证，并返回数据库实际、排序去重的 role codes；显式 identity 存在但 disabled 或授权链失效时固定拒绝，不能绕到 public fallback；
- 只有 app 明确配置 `tenant_s1_public` 且绑定同 tenant 的 public user/S1 scope，完全没有显式 identity 的同企业 user sender 才可回退。跨 tenant 与 bot/app sender 在 principal 查询前拒绝；该能力只覆盖 S1 公开知识问答和已批准 AG23 基础档位，不授权受限原文、未批准评分或报告发布；
- 单聊在应用、租户和上述显式/public 授权全部有效时允许；不同 `p2p chat_id` 即使共享 public principal 也形成不同 Conversation；
- 群聊额外要求服务端登记为同租户内部群且事件包含对配置机器人 `open_id` 的明确 mention；
- 未 @、bot/app sender 只记录忽略；跨租户、未知应用/身份、未授权群和非法契约记录拒绝；
- accepted ingress 同事务保存 `principal_source=explicit_identity|tenant_s1_public`；拒绝/忽略不保存 principal source；
- `event_id` 是传输唯一键，`message_id` 是业务唯一键，formal Idempotency-Key 由服务端哈希派生；
- 回调事务只持久化入站事实、确保 formal Conversation 并提交/复用 Command。Dify、评分和卡片发送均在回调外；
- AG23 本轮不增加公式，只冻结服务端唯一候选、零/多候选澄清以及伪造 UUID 不驱动评分的边界。

## 第 2 轮离线出站边界

- `FeishuCardProjection` 只由已提交 formal public event 与 S1 正式 assistant message 的已授权公开字段重建；卡片只包含公开 markdown、受控 citation/result ID、limitations 与 trace/request ID。Prompt、思维链、provider raw、受限原文和未批准评分没有字段入口，也不会写入投影或出站审计。
- migration `0008_task011a_feishu_outbound` 新增 `feishu_card_deliveries` 与 append-only `feishu_card_delivery_attempts`；`0009_task011a_delivery_app_idx` 只补齐 delivery 的 `(tenant_id, app_id)` 子表索引，不改变既有事实或权限。一个 accepted ingress/command 只绑定一条初始 reply/card 事实；数据库触发器阻止阶段回退、final 投影覆盖、初始卡片绑定覆盖和未授权的投递状态回退。runtime role 对投递事实只有 SELECT/INSERT/UPDATE，对尝试审计只有 SELECT/INSERT；没有 DELETE。
- migration `0010_task011a_public_s1_audience` 为 app 增加默认关闭的 audience/public user/public scope 组合约束与同 tenant 外键，并为 accepted ingress 增加 principal provenance；它不改 runtime grants，也不把既有 app 自动切换为 public。
- projector 只消费已提交 PostgreSQL 事实；dispatcher 在独立事务领取租约，在事务外调用可注入 Fake client，再用新事务记录结果。发送成功但落库前崩溃时，稳定 UUID 在平台一小时幂等窗口内允许 at-least-once 重试；窗口外自动首卡重试 fail closed，并记录 `FEISHU_DELIVERY_OUTCOME_UNKNOWN` 终态，等待受控人工核对。
- Fake client 无 SDK、无网络：初始操作必须 reply 原消息并创建 interactive card，之后只能更新本应用发送的同一张 card；重验 30KB card 上限、14 天更新窗口和每卡 5 QPS（200ms）边界。超时/限流/5xx 有限指数退避加抖动；4xx 与消息不可更新进入审计终态。最后一次发送后租约失联也会补偿为 `FEISHU_DELIVERY_OUTCOME_UNKNOWN`，不会静默停在 leased。
- 手工 replay 只允许 `RETRY_EXHAUSTED` 投递，并增加一个新的有限尝试窗口；它不重跑 formal Command、Dify 或评分。停用 Feishu delivery profile 时 dispatcher 不领取也不发送，Web/formal 路径不受影响。

## 第 3 轮官方 SDK 运行时边界

- `lark-oapi` 精确固定为稳定版 `1.7.1`，只从独立 `feishu_worker` 进程的显式启动路径动态加载。Web/formal import、默认测试和禁用 profile 均不导入 SDK、不读飞书/数据库凭据、不构造客户端或连接网络。
- 长连接只注册 v2 `im.message.receive_v1`。官方 typed object 必须经 `json.loads(lark.JSON.marshal(data))` 后进入既有严格规范化与领域契约；SDK 负责长连接鉴权和传输，不复制 HTTP webhook 验签解密。
- SDK 同步 callback 通过专用 asyncio 线程桥接到 PostgreSQL 入站服务，不在 SDK event loop 中调用 `asyncio.run`。`accepted/replayed/ignored/rejected` 正常返回；超时、内部错误和 `retry` 只抛固定 `FEISHU_CALLBACK_RETRY`，供 SDK 触发平台重推。
- 每个 worker 进程只构造一个 `ws.Client`，保留 SDK 的自动重连默认值。WS 与 REST SDK 日志均固定为 `ERROR`，禁止 `DEBUG`/`INFO` 原始 payload 或连接 URL 日志；业务异常仅输出固定 code，不输出 token、secret、数据库 URL 或 raw response。
- callback 外的有界 worker 只发现 accepted ingress、已有 delivery 和更新的 PostgreSQL formal public event，驱动第 2 轮 projector/dispatcher；不扫描或重跑 formal Command、Dify、评分。后台投递任务异常会由 supervisor 使独立进程以固定失败码退出，不能在继续接收入站时静默停投递。
- 初始发送通过官方 reply API，把 interactive card 作为对原消息的回复，并只使用服务端稳定 card UUID；后续只 patch 已绑定的本应用 card message。同步 API 在线程池中隔离，最终 wire JSON 再验证 UTF-8 `<=30KB` 且 `config.update_multi=true`；错误只映射为既有脱敏 retryable/terminal code。

运行、最小权限、停用和回滚步骤见 `docs/feishu/RUNBOOK.md`。当前记录只有可注入 Fake 的离线证据，不声称已配置企业应用、建立真实连接或发送真实卡片。

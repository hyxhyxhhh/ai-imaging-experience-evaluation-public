# ADR-0006 正式 Web 工作台、loopback 同源代理与持久命令恢复

状态：accepted
日期：2026-08-06

## 背景

TASK-004 已把 formal local MVP API 接入 PostgreSQL，并提供 Bearer 鉴权、202 消息命令、Job/dispatcher 和持久 outbox 事件重放。现有 Web 仍使用 legacy 同步 DTO 和进程内会话。浏览器不能持有 local MVP Bearer，而原生 EventSource 也不能安全注入自定义 Authorization。TASK-005 需要在不改变后端身份事实、不引入公网部署的前提下形成正式浏览器闭环。

## 决策

1. TASK-005 Web 只依赖 formal OpenAPI 与 `/api/v1`，不运行时识别或接受 legacy 同步回答 DTO。legacy app/Web 代码可以留在版本历史和后端回归中，但不进入正式页面 composition。
2. 本地 MVP 使用 Vite dev server 作为同源代理。浏览器只请求相对 `/api/v1/...`；代理进程从非 `VITE_` 环境变量读取 `LOCAL_MVP_AUTH_TOKEN`，删除浏览器提交的 Authorization、Cookie 和身份/scope 头，再注入服务端 Bearer。
3. 代理目标只允许 `http://127.0.0.1:<configured-port>`，路径只允许 `/api/v1`。禁止动态目标、非 loopback、userinfo、query、fragment 和开放转发。token 缺失或不满足配置门禁时 fail closed，不请求上游。
4. Vite config 不调用 `loadEnv` 或扫描本地 `.env`。local MVP 的数据库和 Bearer 仍由受控启动环境提供；前端 bundle、DOM、Web Storage、URL、日志、截图和 fixture 不含 token。
5. PostgreSQL Conversation/Message、Job status 和 outbox event 是 Web 唯一事实。提交显示乐观用户占位，但终态必须重新读取消息；服务端结果覆盖客户端占位。
6. persisted SSE 以 event ID 与 `Last-Event-ID` 重放并去重。由于 TASK-004 endpoint 是有限事件响应而非无限推送，Web 采用有界重连和 command polling fallback；切换 Conversation 或卸载时取消旧 controller/timer，事件不得跨 Conversation 合并。
7. 客户端重试使用同一稳定 Idempotency-Key；只有用户明确发起新的输入才生成新 key。浏览器停止等待不等于取消 PostgreSQL Job，界面不得使用“停止任务”措辞。
8. 正式产品采用轻量浅色工作台：可折叠会话侧栏、中央消息阅读列、低噪声状态区和移动 drawer。业务状态优先，trace/request/job ID 仅在错误或运行详情中按需显示。
9. 当前 Assistant 只展示 formal `assistant_answer` 文本与 limitations。未来结构化 citation/score/comparison/quality/clarification/report 必须由正式 OpenAPI discriminated union 与后端 snapshot 提供；前端不得解析 Markdown 提取分数或业务事实。
10. 当前 Dataset 权威性显示为部门已批准，但 retrieval 未连接时只显示“知识服务待接入”。零网络 local Gateway 不产生 Citation、分数、Provider 或结果引用，也不被产品界面命名为知识 Provider。
11. Conversation 路由是前端临时状态的隔离边界。草稿按 Conversation ID 分桶；错误、乐观消息、重命名/归档对话框、重试语义、提交锁和本地 `activeCommand` 阶段必须按路由会话隔离。路由切换时丢弃旧会话的本地 submitting/paused/error 状态；返回会话后只从持久事件和权威消息恢复 queued/running 或终态。迟到的 create/submit 结果只能更新它的目标资源，不得覆盖用户后来选择的会话或强制导航。
12. formal Message 列表的无游标请求返回最新可见窗口，窗口内仍按 `created_at, id` 正序。`nextCursor` 指向下一个更早窗口；Web 以 infinite query 向前加载、去重并保持滚动锚点。通用 repository 的原正向分页语义保留，只有 formal owner API 使用最新窗口模式。

## 影响

- TASK-005 的本机启动顺序固定为 migration/bootstrap -> formal API -> 带 server-only token 的 Web proxy。
- 内网部署不能直接把 Vite dev server 当生产代理；需在批准的 Web server/gateway 复现相同的 loopback/upstream allowlist、header stripping、token 注入和 SSE 透传边界。
- 前端 Query key 必须包含 Conversation/Command 资源身份；恢复逻辑以 URL + PostgreSQL 资源为准，不依赖 localStorage。
- formal Message cursor 是不透明的“更早窗口”游标；客户端不得根据游标内容自行推测时间或 ID。
- 本 ADR 不批准真实 Dify、知识回答、评分、文件上传、复核或报告发布。

## 被否决的替代方案

- `VITE_LOCAL_MVP_AUTH_TOKEN`：会把秘密编译到浏览器 bundle。
- 浏览器在 fetch/EventSource 中直接持有 Bearer：扩大秘密暴露面，刷新和日志也难以控制。
- 通过 query string 传 token：会进入 URL、历史、代理日志和截图。
- 前端继续调用 legacy 同步接口：无法证明 PostgreSQL、Job、重启和事件恢复。
- 把 local Gateway 结果包装成知识命中或结构化卡片：没有 Citation/Evidence/result snapshot，属于伪造业务事实。

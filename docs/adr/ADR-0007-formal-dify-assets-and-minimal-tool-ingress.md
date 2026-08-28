# ADR-0007 正式 Dify 资产与最小工具入口

状态：accepted

日期：2026-08-06

## 背景

企业 Dify 后续需要通过七个受控工具调用 FastAPI 业务能力。直接把 formal 或 legacy 应用放到临时 HTTPS 地址后会同时暴露数据库状态、会话、消息、健康检查、在线 OpenAPI 和其它路由；复用 Dify App Key、local MVP Browser Bearer 或让浏览器直连工具也会破坏凭据与权限边界。当前评分引擎尚未实现，因此工具入口还必须避免用 synthetic fixture 冒充正式业务能力。

当前唯一 Dataset 的资料已通过部门审批，权威状态为 `department_approved`；结构化准备度、检索稳定性和来源定位质量是独立事实。此项决定不授权 Dify/LLM 计算正式分数，确定性评分仍只允许由 FastAPI 规则注册表/评分引擎执行。

## 决策

1. 冻结企业 Dify 管理域、Service API、Chatflow UUID、唯一 Dataset、模型和已核实节点清单，详见 TASK-005A。后续 `/info` 必须验证 `advanced-chat`。
2. 企业批准的 HTTPS 地址优先。若企业网络没有现成入口，允许后续 MVP 验证使用临时、可撤销、最小暴露面的 HTTPS 隧道；TASK-005A 只准备本地入口，不创建隧道。
3. 新建独立 FastAPI composition root。它不挂载 formal/legacy app，只注册七个 Dify Tool POST；关闭 docs、redoc、在线 OpenAPI、CORS 和静态文件。
4. 入口进程只允许绑定 `127.0.0.1`。未来隧道只能转发该独立端口，不能转发 formal API、PostgreSQL 或 Web 服务。停止隧道或入口即撤销访问。
5. 工具使用独立 `DIFY_TOOL_API_TOKEN`；它不得等于 `LOCAL_MVP_AUTH_TOKEN` 或 `DIFY_API_KEY`。凭据、隧道 URL 和日志不进入 Git、前端、查询参数、错误或业务日志。
6. 入口在读取 body 前验证 Origin、method、profile、Bearer、Content-Type、Content-Encoding、Transfer-Encoding 和 Content-Length；只接受 identity 编码且 raw/decoded body 均限制为 32 KiB。
7. 入口提供有界并发、per-token/per-endpoint 速率限制和硬超时。所有响应 no-store，错误使用统一脱敏 envelope，日志采用字段白名单。
8. 七工具使用公共 router/service 边界；legacy/formal 可以继续注入原有 gateway 以保持回归，但专用入口注入非 synthetic 的未就绪 gateway。
9. 当前未接入真实业务能力时，专用入口只返回正式契约允许的 `insufficient + text`，且 `resultRef`、事实、证据和上下文更新为空。它不读取 PostgreSQL，不访问外部服务，不产生正式评分。
10. 提供离线、确定性、无 server/token 的七工具 OpenAPI 产物供 Dify 编排参考；运行入口本身不提供在线 schema。

## 安全与运维边界

- 默认 import 和错误 profile 不读取数据库配置、不创建 Engine、不访问 DNS/HTTP。
- 日志只允许 requestId、toolName、statusCode、durationMs 和 errorCode；禁止正文、Authorization、响应事实、数据库 URL、Provider Key 和异常原文。
- 临时隧道的创建、URL、撤销、访问日志检查和企业 Dify 发布属于后续受控任务；必须先通过 TASK-005A 独立 Review。
- 回滚顺序是停止隧道、停止入口、轮换工具 token、回滚 Dify 发布；不删除数据库事实。

## 被否决的替代方案

- 暴露整个 formal/legacy app：路由面过大，并会把会话、状态和 schema 带到临时入口。
- 浏览器或 Dify 复用 local MVP/Dify App token：跨越信任域且无法独立撤销。
- 继续使用 FakeBusinessCapabilityGateway：会产生 synthetic 评分/比较，无法作为正式入口基础。
- 在运行 app 上开放 `/openapi.json`：扩大侦察面，且不利于固定发布契约。
- 用反向代理规则隐藏多余路由：安全边界只存在于外层配置，误配时整个应用仍会暴露。

## 影响

- 新增专用本地入口、启动器、离线 OpenAPI、对抗测试和环境配置名。
- legacy/formal 七工具路由改为公共 router 注入，不改变其既有回归语义。
- TASK-005B/005C、Dify 页面编排、临时隧道和真实评分保持未启动。

# TASK-DEMO-002 未清洗 Dify 测试智能体接入 Web Demo

状态：done
实施者：Codex
审查：独立 Codex review 对话
关联里程碑：M0 / TASK-005C POC
前置补丁：TASK-DEMO-001 重复引用 P1

## 背景和目标

在第一周 FakeProvider Web Demo 已可重复运行的基础上，按已确认并更新的 Dify Chatflow Service API 契约接入显式 `dify_test` profile。真实 Adapter 只允许服务端发起流式请求，将未清洗知识库检索命中标记为 `unverified`，保留 Provider 会话关联和受控引用，同时继续以 FakeProvider 作为默认、零网络、可回归路径。

本任务不把未清洗 Dify 回答升级为正式知识，不改变确定性评分、审批和报告发布边界。

## 范围

- 增加 `AnswerStatus.UNVERIFIED` 和 `CitationDataStatus.UNVERIFIED`，前后端明确展示未清洗测试语义；
- 实现 `DifyApiAdapter` 对 `POST /chat-messages` 的 streaming SSE 消费；
- 支持 `agent_message`、兼容 `message`、`message_replace`、`message_end`、`error` 和 `ping`；
- 永久丢弃 `agent_thought`，确定性剥离最终回答中的 `<think>` 推理块，忽略未启用的文件/TTS 事件，对未知事件只记录脱敏类型；
- 引用采用企业 Dify 官方两级契约：首选 SSE `message_end.metadata.retriever_resources`；SSE 无引用时，以相同 user/conversation 查询 `GET /messages`，同时精确匹配 message ID 和 conversation ID 后读取引用；
- 历史引用 GET 最多 3 次、总预算不超过 2 秒，`POST /chat-messages` 始终只发送一次；
- 解析 `retriever_resources`，限制唯一 Dataset，以 `dify:{dataset_id}:{document_id}:{segment_id}` 生成稳定引用 ID 并去重；
- 由 Repository/ChatService 显式读取最近 Provider conversation ID，首次省略、后续传回；
- 使用服务端固定 `web-demo-demo-user` 和 `X-Trace-Id`，不接受前端 Provider 上下文；
- 在显式 `dify_test` profile 下通过 `/info.mode=advanced-chat`、`/parameters` 做 readiness；
- 增加响应字节、事件、引用和回答长度上限，流式 POST 不自动重试；
- 更新 Web 的 DifyTest、未清洗知识库、非正式结论和禁止正式用途标识；
- 使用 MockTransport 完成默认零网络契约/集成测试，并提供受控真实 smoke 脚本；
- 作为前置补丁修复所有 Citation knowledgeId 唯一性及 conflict 不同引用数量校验。

## 非范围

- 不上传、清洗、修改或提交真实 Dify 知识正文和 retriever content；
- 不接入 TranAI，不改变第一阶段 `basic_qa` 路由；
- 不实现 `/chat-messages/{task_id}/stop`；前端取消仍只取消本地 HTTP 请求；
- 不实现 PostgreSQL/Redis、持久 WorkflowRun、恢复、重试队列或 Provider 会话数据库；
- 不创建正式规则、正式 Citation 定位、ruleVersion、分数、审批或报告；
- 不从 `node_finished.inputs/process_data/outputs` 或 `workflow_finished.outputs` 提取引用；
- 不从浏览器请求 Dify，不把 Key、Base URL、Dataset 配置或 Provider 原始错误暴露给前端；
- 不修改 `knowledge_research/` 或真实业务资料。

## 输入和依赖

- `AGENTS.md`、Codex 调整附录、MASTER PLAN、DECISION LOG；
- `TASK-DEMO-001` 已实现的 contracts、Gateway、Citation 校验、Web 和测试；
- `Dify知识库上传前数据清洗规则.md`；
- 已确认 Dify Chatflow Base URL、Bearer 鉴权、streaming 请求/SSE/ready 契约；
- Python 3.12、FastAPI、Pydantic v2、httpx、uv；React、TypeScript、TanStack Query、Playwright、pnpm；
- 本机被 Git 忽略的 `.env`，只有真实 smoke 时才需要 Key 和预期 Dataset ID。

## 修改模块

- 契约：`src/contracts/`、受控 OpenAPI、生成 TypeScript 类型；
- 领域：`src/imaging_domain/chat_service.py`、Repository Provider 会话读取边界；
- Provider：`src/provider_adapters/` 内 Dify SSE、引用映射、readiness 和 Fake 回归；
- API/配置：`apps/api/config.py`、`apps/api/main.py`、`.env.example`；
- Web：`apps/web/src/` 的状态、回答和限制展示；
- 测试：`tests/api/`、`tests/contracts/`、前端单测与 Playwright；
- 文档：本任务、MASTER PLAN、README 和必要 ADR。

## 契约/数据/状态影响

- `AssistantAnswer.status` 新增 `unverified`，只表示未清洗测试检索命中；
- `Citation.dataStatus` 新增 `unverified`；该状态的 `ruleVersion` 必须为空；
- unverified Citation 仅保留 Dify dataset/document/segment 标识和 document name，用于稳定 ID、服务端复验和受控展示；历史消息中的 answer、query、inputs、content、score 和其他原始数据立即丢弃；
- Web 可展示 Provider message/conversation ID，但不得据此把未清洗引用升级为正式来源；
- `HealthResponse` 增加知识状态，真实测试为 `uncleaned_test`；
- Dify Provider conversation ID 继续保存在 AssistantAnswer，Repository 仅从已保存消息显式读取；
- InMemoryRepository 和进程重启清空限制不变；不新增数据库 Schema 或 migration；
- Fake success/confirmed、insufficient、candidate conflict、unsupported 语义保持不变。

## 前置补丁：TASK-DEMO-001 重复引用 P1

- 所有 AssistantAnswer Citation 的 `knowledgeId` 必须唯一；
- 重复 ID 返回 `PROVIDER_OUTPUT_INVALID`；
- conflict 至少需要两个不同 knowledgeId；复制同一个 Citation 不能构成冲突；
- 校验失败只保存用户消息，不保存助手消息；
- 增加两个相同 `demo-conflict-candidate-a` 的对抗回归；
- 前置补丁独立提交，TASK-DEMO-001 只增加最小追溯记录，状态继续为 `review`。

## 验收条件

- [x] 默认 FakeProvider 启动和全部历史回归不访问外部网络；
- [x] 只有 `APP_ENV=dify_test`、`DIFY_PROVIDER=dify_test` 且配置完整时真实 Adapter 才可联网；
- [x] 请求体只含约定字段，首次省略 conversation_id，后续传回，user 由服务端固定；
- [x] `X-Trace-Id` 只通过 Header 传递；
- [x] SSE 回答拼接/替换/结束、错误、边界和安全规则全部有自动化覆盖；
- [x] `agent_thought` 不进入日志、API、Repository、fixture 或截图；
- [x] 最终 `message` 中完整、未闭合或孤立的 `<think>` 标记不会进入 API、Repository 或 Web；
- [x] SSE 引用优先；仅在其为空时使用有界历史 GET，并精确匹配 message/conversation ID；
- [x] 只接受预期 Dataset，引用稳定、去重、有限且标记 unverified；
- [x] 未清洗命中不返回 success/confirmed，不虚构 ruleVersion 或正式定位；
- [x] 重复引用 P1 对抗测试通过；
- [x] readiness 严格校验 Chatflow `advanced-chat`、retriever resource 和 inputs 契约，错误完全脱敏；
- [x] Web 持续显示 DifyTest/未清洗/测试非正式用途限制，Fake 模式标识保持正确；
- [x] 全量后端、前端、Playwright、安全扫描和浏览器验证完成；
- [x] 真实 smoke 仅在本机 `.env` 显式启用；使用稳定命中问题后退出码 0，验证 `unverified`、非空预期 Dataset 引用及两个 Provider ID；
- [x] 实施完成时保持 `review`；独立 Review 通过且无新增 findings 后由开发对话更新为 `done`。

## 必测用例

- 首次与后续 Dify conversation ID；空 inputs、原始 query、固定 user、X-Trace-Id；
- `agent_message/message` 拼接、`message_replace`、`message_end` 与 retriever resources；
- SSE 引用优先且不请求历史；历史兜底精确匹配、最多 3 次轮询、并发错配、空引用与 POST 仅一次；
- 历史响应超限、压缩、超时、非法 JSON/结构、非预期 Dataset 与敏感正文零泄露；
- `ping` 忽略，`agent_thought` 和最终回答 `<think>` 块零持久化/零日志；未知事件只记录类型；
- SSE error、HTTP error、malformed JSON、缺少 message_end、超长/超量响应；
- 非预期 Dataset、重复 segment、重复 knowledgeId、相同引用 conflict；
- `/info` 必须为 `advanced-chat`，`/parameters` 必须满足 retriever_resource/user_input_form；
- Key/未清洗正文不进入 OpenAPI、dist、日志、错误、fixture、截图或 Git；
- FakeProvider 原后端、前端、Playwright 回归全部通过。

## 风险和回滚

- 风险：未清洗知识内容含冲突、错误或敏感信息。控制：仅 unverified/insufficient/conflict，丢弃 retriever content，不进入正式业务状态。
- 风险：流式解析异常、无限响应或压缩膨胀。控制：请求显式声明 `Accept-Encoding: identity`，任何非空且非 `identity` 的响应编码都在读取正文前拒绝；正文使用 `aiter_raw()` 增量读取，并分别限制总响应、逻辑缓冲、当前行、当前事件、事件数、引用数和回答长度，无 POST 自动重试。
- 风险：Provider 会话串线。控制：按本地会话从 Repository 读取最近同 Provider conversation ID，后续响应必须严格回显相同 ID，user 由服务端固定。
- 风险：历史消息查询并发串线或泄露未清洗正文。控制：查询同时绑定固定 user 和 conversation ID，结果同时精确匹配 message/conversation ID；只映射引用标识和 document name，立即丢弃 answer、query、inputs、content、score 和其余原始字段。
- 风险：Provider 把推理正文写入最终 `message` 而非 `agent_thought`。控制：构造 AssistantAnswer 前确定性剥离完整、未闭合和孤立的 `<think>` 标记，并用完整 API/Repository 对抗测试验证。
- 风险：配置误开启外网或绑定错误应用类型。控制：默认 fake；真实路径同时要求显式 profile、固定 Chatflow HTTPS Base URL、Key、Dataset 和 uncleaned_test 状态，readiness 只接受 `advanced-chat`。
- 风险：取消本地请求后 Dify 仍生成。控制：UI 和任务明确未实现 stop，不宣称 Provider 已停止。
- 回滚：前置 P1 补丁可独立保留；Dify 接入提交可整体回退，恢复 Fake-only 装配，不涉及数据库迁移或外部写入清理。

## 实施记录

- 2026-08-04：完整读取治理基线、TASK-DEMO-001、清洗规则及现有 Provider/Citation/API/Web/测试实现。
- 2026-08-04：本机工作树起点 `2345f82` 干净；`.env` 不存在，真实 smoke 当前缺本机 Key 和预期 Dataset，默认实现不因此阻塞。
- 2026-08-04：按用户建议建立独立 TASK-DEMO-002，未扩大处于 Review 的 TASK-DEMO-001。
- 2026-08-04：提交 `bbb2041` 建立独立任务契约；提交 `4968195` 独立关闭 TASK-DEMO-001 重复 Citation P1，两个相同 `demo-conflict-candidate-a` 现返回 502，且只保存用户消息。
- 2026-08-04：提交 `42d01bb` 完成 Dify Agent streaming Adapter、显式 profile、readiness、未清洗引用、Provider 会话关联、Web 状态、MockTransport 测试、ADR 和受控 smoke 脚本。
- 2026-08-04：完整 diff 自查后收紧知识版本默认条件和 DifyTest Citation 的服务端知识版本绑定；全量 pytest 增至 50 项。
- 2026-08-04：实际浏览器验证 Fake 四类状态、引用、7 步公开事件、API 断开和显式但未配置的 DifyTest 503 页面；最终恢复默认 FakeProvider 演示服务。
- 2026-08-05：第二轮独立 Review 判定不通过，登记 P1 2 项、P2 1 项：无换行 SSE 可绕过响应上限、Provider conversation ID 可切换、零引用 smoke 可假通过；TASK-DEMO-001 重复引用 P1 已确认关闭，本任务继续保持 `review`。
- 2026-08-05：提交 `8569e60` 修复第二轮 findings。SSE 与 readiness 改用原始字节增量读取；无换行对抗流在读取第二个 8 字节分块时即拒绝，未读取后续 102,400 字节；新增行、事件和逻辑总缓冲上限回归。
- 2026-08-05：已有 Provider conversation ID 时要求 `message_end` 严格回显相同值；切换响应返回 `DIFY_CONVERSATION_MISMATCH` 502，完整 API 测试确认消息只保存 `user/assistant/user`。
- 2026-08-05：真实 smoke 改用已冻结首期覆盖问题；仅 `unverified`、非空预期 Dataset 引用、正确知识版本和两个 Provider ID 全部成立时返回 0。insufficient/零引用写入脱敏 `inconclusive` 并返回 6，`all([])` 不再为真。
- 2026-08-05：第三轮独立 Review 确认第二轮 2 个 P1、1 个 P2 均已关闭，新增 P2：HTTPX `aiter_bytes()` 会在应用大小检查前自动解压 gzip/deflate，存在压缩膨胀瞬时内存风险；任务继续保持 `review`。
- 2026-08-05：提交 `b36cd6b` 关闭第三轮 P2。SSE 与 readiness 请求均固定 `Accept-Encoding: identity`，Provider 仍返回非 `identity` 编码时在读取正文前拒绝，并统一使用 `aiter_raw()`；gzip/deflate 对抗测试以 200 万字节解压载荷验证两条路径均未读取首个 Provider chunk。
- 2026-08-05：Codex 未完整读取用户指定的企业 Dify“访问 API”页面，错误地从管理页面域名和公共文档推断 Service API 地址，提交 `6155af6`/`98cbd64` 因此错误绑定 `https://dify.example.com/v1`。随后根据目标 Chatflow“访问 API”页面显示的基础 URL 纠正为 `https://dify-service.example.com/v1`；管理页面域名不是 Service API，并在 readiness 实测中返回 404。防复发约束：企业私有 API 地址必须以目标应用“访问 API”页面的完整可见契约为事实源，不得从管理页面 URL 或公共文档推断部署域名。
- 2026-08-05：提交 `5f31bce` 关闭上述 P1：Adapter、README、ADR 与测试统一恢复到 Service API 域名；`.env.example` 按安全契约只保留空配置名。配置仍为精确白名单，因此 HTTP、查询参数和管理页面域名均不能进入 configured/ready 状态；`advanced-chat` readiness 契约保持不变。
- 2026-08-05：在最新“新 Key 与 Dataset ID 配齐前不要执行真实 smoke”指令之前，曾对本机显式 profile 做两次受控检查：管理页面域名 readiness 为 404；恢复 Service API 后 readiness 通过，但消息结果为 `insufficient`、引用 0、两个 Provider ID 存在，smoke 退出码 6 并记录为脱敏 `inconclusive`。该结果不是联调通过；最新指令后未再发起任何真实 Dify 请求。
- 2026-08-05：本机 `.env` 已存在且被 Git 忽略；其值不写入任务、日志、fixture、命令、截图或提交。新的 Key 与预期 Dataset ID 经业务侧明确确认前，不执行真实 smoke、不虚报已联调。
- 2026-08-05：业务侧确认本机 `dify_test`、Service API、Key、预期 Dataset、知识状态与 Adapter configured 门禁全部通过并授权真实请求。执行 `uv run --env-file .env python scripts/dify_smoke.py`：readiness 通过，真实 Chatflow 返回 Provider conversation/message ID，但答案状态为 `insufficient`、引用 0，脱敏产物记录 `outcome=inconclusive`、`allCitationsUseExpectedDataset=false`、未记录回答或检索正文。脚本走到定义的返回码 6 分支；当前命令执行工具把该返回码呈现为 1，离线 `SystemExit(6)` 对照复现了同一呈现结果。未将结果视为接通成功，未把 WebDemo 切换到真实 Provider。
- 2026-08-05：按企业 Dify“访问 API”页面补充官方两级引用契约。提交 `dab5552`：SSE 引用优先；仅在 SSE 无引用且已有两个 Provider ID 时执行有界 `GET /messages`，同时精确匹配 message/conversation ID；历史原始正文不映射、不记录、不保存、不返回，POST 不重试；稳定 ID 更新为 `dify:{dataset_id}:{document_id}:{segment_id}`。Smoke 稳定问题更新为“影像体验打分模型包含哪些核心模块或指标层级？”。
- 2026-08-05：`dab5552` 后真实 smoke 首次返回退出码 0，证明 readiness、鉴权、网络、预期 Dataset 非空引用、`unverified` 和两个 Provider ID 成立。随后真实 Web 浏览器验收发现 Provider 把推理内容放入最终 `message` 的 `<think>` 块；该轮结果立即作废，未作为验收证据，也未保存真实截图或原文到仓库。
- 2026-08-05：提交 `5e69d8c`，在 AssistantAnswer/Repository/API 之前确定性剥离完整、未闭合和孤立的 `<think>` 标记，并加入完整 API/Repository 对抗测试。修复后再次执行真实 smoke，退出码仍为 0；重启清空 InMemoryRepository 后重新浏览器验证，页面显示 DifyTest、`unverified`、4 条预期 Dataset 引用、两个 Provider ID 和受控引用字段，未再出现推理内容。
- 2026-08-05：本机忽略文件 `.env` 的非秘密 `KNOWLEDGE_VERSION` 修正为 Dify 未清洗测试版本；未读取、打印或提交 Key/Dataset 值。真实服务保持显式 `dify_test`，默认自动化与默认配置仍为 FakeProvider/零外网。
- 2026-08-05：独立 Review 完整审查 `d5cb668..997b575`，结论通过，P0/P1/P2/P3 均无新增 findings。Review 复跑 Ruff、mypy、pytest `82/82`、前端契约/lint/build、Vitest `11/11`、强制自启动 Playwright `6/6`，并完成真实浏览器、默认/空配置 smoke 和敏感信息复验；Review 未修改代码。按流程将本任务更新为 `done`。

## 完整验证命令与结果

- `uv sync --frozen`：退出码 0，34 个包锁定检查通过。新 shell 首次因 PATH 未包含已安装 uv 失败；恢复已安装 `uv 0.11.32` 路径后按原命令成功，未改用全局 pip。
- `uv run ruff check .`：退出码 0，`All checks passed!`。
- `uv run pytest`：最终退出码 0，收集并通过 `82/82`；`uv run pytest tests/api/test_dify_adapter.py tests/api/test_dify_smoke.py -q` 最终定向回归退出码 0、`53/53`，覆盖两级引用、精确消息匹配、POST 单次、历史安全边界、推理剥离及 smoke 门禁。
- `uv run mypy apps src tests scripts`：退出码 0，30 个源文件无问题。
- `pnpm --dir apps/web install --frozen-lockfile`：退出码 0，锁文件无变化，pnpm 11.9.0。
- `pnpm --dir apps/web contracts:check`：退出码 0，受控 OpenAPI/生成类型无漂移。
- `pnpm --dir apps/web lint`：退出码 0，包含契约检查，ESLint 零 warning。
- `pnpm --dir apps/web test`：退出码 0，Vitest `11/11`。
- `pnpm --dir apps/web build`：退出码 0；产物 JS 633.49 kB、gzip 206.28 kB；保留单 chunk 大于 500 kB 的非阻塞 warning。
- `pnpm --dir apps/web exec playwright test --update-snapshots`：退出码 0，Chromium `6/6`；因新增 Provider ID 受控展示更新 4 个 golden。随后不带更新参数正常复跑，退出码 0、`6/6`，确认门禁可重复。
- `uv run python scripts/dify_smoke.py`：退出码 2，因显式 smoke 开关未启用而在发网前停止。
- 显式设置 smoke/profile 但保留空 Key/Dataset 后再次运行：退出码 2，报“local Dify configuration is incomplete or outside the contract”，仍未发起真实网络请求。
- `uv run --env-file .env python scripts/dify_smoke.py`：两级引用与稳定问题实现后首次真实运行子进程退出码 0；发现并修复最终 message 推理泄露后再次真实运行，子进程退出码仍为 0。最终脱敏证据只记录 `passed`、`unverified`、非空引用、预期 Dataset 校验和两个 Provider ID 存在，不保存回答、检索正文、ID 原值或 Key。
- MockTransport smoke 回归：insufficient、零引用、缺 Provider ID 返回 6 且产物 `outcome=inconclusive`、`allCitationsUseExpectedDataset=false`；具有预期 unverified 引用和两个 Provider ID 时才返回 0。
- 压缩膨胀定向验证：gzip/deflate 载荷解压规模均为 2,000,000 字节、压缩后小于 5,000 字节；SSE 返回受控 `DIFY_CONTENT_ENCODING_UNSUPPORTED`，readiness 返回 false；两者 `CountingByteStream.yield_count=0`，证明在读取正文前拒绝。
- 安全扫描：本机 `.env` 存在但 `.gitignore` 命中且 Git 跟踪数为 0；remote 0；曾发现 `.env.example` 被误填敏感配置，提交前已清空 Key/Dataset 并恢复 `DIFY_SMOKE_ENABLED=false`。最终 Git 跟踪文件中的 `app-…` 凭据模式 0、私钥标记 0；前端 dist 中 Key 名、Bearer、Dify 域名和 `app-…` 凭据模式 0；diff 个人绝对路径 0；`git diff --check` 退出码 0。测试凭据仅使用 synthetic sentinel，不是真实 Key。
- 最终证据提交前复扫：Git 跟踪凭据文件 0、私钥文件 0、跟踪 `.env` 0、前端 dist 敏感文件 0、diff 个人路径命中 0、remote 0；`.env` 明确处于 ignored 状态，`git diff --check` 退出码 0。

## 截图路径

- 运行截图（Git 忽略）：`tests/artifacts/web-demo/desktop-success-1440x900.png`、`mobile-success-390x844.png`、`tablet-1024x768.png`、`insufficient-1440x900.png`、`conflict-1440x900.png`。
- 受控 golden：`apps/web/tests/__screenshots__/chromium/chat.spec.ts/`；因新增 Provider message/conversation ID 受控展示更新后，普通截图回归 `6/6` 通过。
- 应用内浏览器真实 Dify 验证：稳定问题返回 `unverified`、4 条预期 Dataset 引用和两个 Provider ID；展开引用只显示 dataset/document/segment、document name、测试命中和不可用于正式结论。安全修复后页面无 `<think>` 推理内容。为避免未清洗回答或引用原文进入产物，本轮真实 Dify 页面不保存截图；自动 Playwright 使用 Fake fixture 验证 1440×900、1024×768 和 390×844。应用页面未产生 console warning/error；浏览器环境出现一次扩展消息通道关闭提示，判定为应用外噪声。

## 已知限制

- 真实 Dify 配置、鉴权、企业网络、readiness、预期 Dataset 引用和 Provider ID 已由两次退出码 0 的受控 smoke 证明；该证据仅代表未清洗测试链路，不代表知识已清洗或正式业务可用；App ID 不作为 `/chat-messages` 请求字段，任何凭据都不得提交或在聊天中提供；
- Provider stop、持久会话和正式知识清洗/发布不在本任务范围；
- 未清洗命中只用于技术链路测试，不能用于评分、审批或报告发布。
- 当前本机 WebDemo 已显式运行 DifyTest profile 供受控演示；仓库和默认启动仍为 FakeProvider。未清洗引用始终为 `unverified`，不能用于正式评分、审批或报告发布。
- 前端生产包仍有 633.49 kB 单 chunk warning；未影响本次功能、响应式和测试门禁，后续性能任务处理代码拆分。
- 当前真实测试凭据曾在聊天中明文出现，必须由具备 Dify 管理权限的人员撤销并轮换；该外部安全动作不在仓库修改范围，轮换后的值仍只能保存在被 Git 忽略的本机 `.env`。

## 实现自查

- Profile/网络：默认 Fake 零网络；真实 Adapter 同时要求双 profile 开关、固定 Service API Base URL `https://dify-service.example.com/v1`、Key、预期 Dataset 与 `uncleaned_test`，readiness 只接受 `advanced-chat`。HTTP、查询参数和管理页面域名 `https://dify.example.com/v1` 均被拒绝；误配单个 DIFY_PROVIDER 不切换默认知识版本。
- 请求/SSE：请求只含确认字段，trace 只走 Header；POST 无重试；错误、未知事件和 readiness 均不记录原始正文。请求只接受 identity 编码，非 identity 响应在正文读取前拒绝；`aiter_raw()` 原始字节在分帧前计数，当前行、事件、逻辑总缓冲及完整响应分别受限；CR/LF/CRLF 与跨分块 UTF-8 在事件边界统一处理。
- 隐私：agent thought、最终 message 的 `<think>` 块、retriever content、历史 answer/query/inputs/score、Key 与 Provider 原始错误不进入 API、Repository、公开事件、日志、fixture、截图、OpenAPI、dist 或 Git；测试仅使用显式 synthetic sentinel。
- 会话/引用：Provider conversation 从 Repository 的已保存助手消息读取；后续响应 ID 不一致会在构造/保存 AssistantAnswer 前拒绝。引用优先取 SSE；仅在为空时有界查询历史，并同时精确匹配 message/conversation ID；稳定 ID 按 dataset/document/segment 派生并去重，受 Dataset 与服务端知识版本绑定；unverified 无 ruleVersion 且不能升级为 success/confirmed。
- P1：ChatService 在保存助手消息前检查所有 knowledgeId 唯一，conflict 至少两个不同 ID；对抗用例验证失败时只有用户消息落库。
- UI：DifyTest 模式持续显示未清洗、非正式和禁止正式用途；503 正文仍能显示真实 Provider/知识状态；Fake 页面与原回归保持不变。
- 范围：没有修改真实资料、`knowledge_research/`、数据库、评分、审批、报告发布或远程 Git。

## 独立 Review 结果

- Review 范围：`d5cb668..997b575`；结论通过，P0/P1/P2/P3 均为 0。
- 后端 Ruff、mypy、pytest `82/82` 通过；前端契约检查、lint、build、Vitest `11/11` 通过；强制自启动 Playwright `6/6` 通过。
- 真实浏览器返回 `unverified`、4 条预期 Dataset 引用和两个 Provider ID；受控引用字段中无 `<think>`、正文、score、query 或 inputs 泄露。
- 默认及空配置 smoke 均在联网前退出 2；`.env` 被忽略且未跟踪，仓库、diff 和 dist 未发现凭据或个人路径，工作树干净且 remote 为 0。
- Review 为强制自启动 Playwright 短暂重启服务，旧 InMemory 会话按设计清空；完成后已恢复 DifyTest Web/API。
- 本 Review 未修改代码；开发对话只记录 Review 结论、更新任务状态与 MASTER PLAN。

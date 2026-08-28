# TASK-005B 金标与首个确定性评分纵向切片

状态：done

- 实施分支：`codex/task-005b`
- 起点：`8e756fd`
- 日期：2026-08-06

## 目标

以部门已审批工作簿的一条明确规则为事实源，完成“自然语言问题 → PostgreSQL 权威测量/规则 → 确定性基础档位计算 → 类型化结果 → 正式 Web”纵向切片，并用 20–30 条自然语言金标覆盖查询、解释、对比、质量、澄清、资料不足和冲突。

## 冻结来源

- 文件：`data/controlled_sources/feishu_exports/2026-07-30/05_test_cases_and_results/基础体验打分模型_测试用例_数据采集.xlsx`
- 文件大小：`269409` 字节。
- SHA-256：`22428990EDB941761D5EFE41B7ED9FB52E1979EA537431BFAF2FC9D7750B627F`。
- 工作表：`数据采集（拍前+拍后图库用例）`。
- 用例：`B23=PreCapture_KEP_04_KEI_10`；标题：`C23=AICAM切换人像大师模式_后摄_切换动效流畅性`。
- `AG23`：最大丢帧数档位，`0/1→100`、`2→90`、`3→80`、`4→70`；其它输入不可评分。
- `AI23`：连续 33ms 次数大于 2 扣 40、连续 100ms 次数大于 0 扣 40。仅登记为批准规则事实，不在本任务执行。
- 历史数据只有通用“连续丢帧次数”，不能替代两个专用变量，不能推断未提供变量为零。

当前来源清单把工作簿定位为 POC/measurement_result，属于较早通用治理描述；结合用户提供的较新业务事实，本任务只把上述文件、Sheet、行、单元格和基础档位规则提升为 `department_approved` 可执行切片。`source_manifest.md` 保持原样，其它行、其它公式和完整评分体系不随之获批。

## 范围

- 冻结 source、rule、measurement、evidence、version、scope、publication 和 score/result 契约。
- 实现受限 JSON DSL、整数/Decimal 计算、规范化哈希、双算一致性和失败关闭。
- 新增 Alembic revision、SQLAlchemy models、repositories 和真实 PostgreSQL 种子导入；源哈希或单元格漂移时拒绝发布。
- 实现 `score_query`、`score_explain`、`comparison_query`、`quality_query`、`context_read`；其余两能力可返回 `insufficient`。
- formal local MVP 使用显式 scoring profile；默认入口继续未就绪、零数据库、零外网。
- Web 展示领导演示级基础档位、对比、解释、质量和澄清卡片，所有结果明确“不含未具备变量的扣分项”。
- 建立 20–30 条自然语言金标、权限/冲突/边界/哈希/幂等/不可变/精确 Evidence 回归。

## 非范围

- 不执行 `AI23` 扣分，不把通用连续丢帧次数映射为 33ms/100ms 变量。
- 不生成完整 KEI、KEP、整体或最终分数；不实现权重聚合、报告发布和人工审批。
- 不授权工作簿其它行/规则，不修改 `source_manifest.md` 或原始工作簿。
- 不访问、修改或发布 Dify，不创建 HTTPS 隧道，不访问外网，不启动 TASK-005C。
- 不读取 `.env` 内容；真实 PostgreSQL 只允许通过已忽略配置文件作为命令参数使用。

## 确定性语义

| 最大丢帧数 | 结果 |
|---:|---|
| 0、1 | 基础档位 100 |
| 2 | 基础档位 90 |
| 3 | 基础档位 80 |
| 4 | 基础档位 70 |
| 缺失、负数、非整数、>4 | `score_unavailable` |

已知样例：VIVO V60 为 `80/70`；CN7C 为 `80/80`；CN5C 为 `100/100`；Reno15 5G 的 `12/37` 均不可评分。禁止插值、外推和保底。

## 验收条件

- [x] 文件哈希、Sheet/单元格和值与冻结事实完全一致；任何漂移在写入业务事实前失败。
- [x] 受限 DSL 不能执行任意代码；边界、缺失和非法输入全部确定返回。
- [x] 双算值与计算哈希一致；规则/输入/版本变化使哈希变化。
- [x] PostgreSQL migration 空库到 head、head/base/head 和 `alembic check` 通过。
- [x] 种子幂等；同 key 异内容冲突；发布事实不可静默覆盖。
- [x] tenant/scope/classification 和 Evidence/规则外键在 repository 与数据库层生效。
- [x] 五项能力返回 `synthetic=false` 且与当前 turn/intent/capability/resultRef/evidence 绑定。
- [x] formal Web 不展示测试/Fake/Demo/synthetic 字样，不把基础档位称为最终分数。
- [x] 20–30 条金标覆盖多种自然语言、歧义、资料不足、冲突、边界和精确引用。
- [x] 默认/空配置零 DB、零外网；真实 scoring profile、全量后端、前端和强制 Playwright 通过。
- [x] 原始工作簿与 `knowledge_research/` 保持只读，凭据、绝对路径和敏感原文不进入跟踪产物。

## 回滚

- 停止 formal scoring profile，恢复未就绪 gateway；正式 Web 不再读取新结果。
- Alembic downgrade 仅删除本 revision 创建的评分切片对象，不删除共享扩展或既有会话事实。
- 已发布事实不原地改写；规则纠错发布新版本并保留旧结果的来源与哈希。

## 实施记录

- 2026-08-06：创建 `codex/task-005b`，冻结源文件哈希、大小、Sheet、行、单元格、基础档位边界和 AI23 不执行边界。
- 2026-08-06：首次工作区依赖定位无输出；随后使用固定的 `@oai/artifact-tool` runtime 对临时副本完成只读 `A1:AQ23` 导入与单元格复核。仅在临时副本中补齐空 comment author 以满足加载器，原始文件大小与 SHA-256 前后不变；临时副本已删除。
- 2026-08-06：新增 revision `0003_task005b_scoring_slice`，建立来源、规则、测量、结果和 Evidence 五表；AG23 发布为唯一可执行规则，AI23 只登记为 `registered_not_executable`。发布事实使用 PostgreSQL 不可变 trigger、tenant/scope/密级约束、规范化哈希与幂等冲突门禁。
- 2026-08-06：formal `local_mvp_scoring` 和独立 `dify_tool_ingress_scoring` 共享 PostgreSQL 权威评分实现。七工具真实 PostgreSQL 验证中五项已实现能力返回当前 turn/intent/capability/resultRef/精确 Evidence；`run_analyze`、`report_facts` 按范围返回 `insufficient`。
- 2026-08-06：正式 Web 通过受控只读结果 API 渲染基础档位、横向对比、计算说明、质量与不可评分状态；Markdown 不参与分数渲染。桌面与移动端截图已人工检查，页面不出现 Fake、Demo、测试智能体或 synthetic 标识。
- 2026-08-10：独立复审 findings 已实施 remediation。保持已应用的 `0003_task005b_scoring_slice` 历史不变，新增 `0004_task005b_scoring_hardening` 收紧规则发布/执行矩阵，并把评分来源和结果纳入 scope clearance 反向降级保护；downgrade 精确恢复 0003 状态。
- 2026-08-10：Provider/Gateway 只能提交 `BaseTierResultRequestV1`，不能提供 ScoreResult。服务端重新从 PostgreSQL 权威来源、规则和测量事实加载并双算；评分正文、结果引用和 Evidence 全部由服务端已持久化结果生成。
- 2026-08-10：scoring profile 启动必须显式配置来源 scope 名称和密级。会话、来源与结果使用同一权威 scope/classification；多 scope、UUID 顺序、跨 scope 和降级均不能漂白事实。
- 2026-08-10：结果内容指纹、并发幂等 winner 重读、完整规则定义哈希、Evidence 精确 1:1 measurement/cell 映射和 seed 全状态矩阵均建立对抗回归。

## 验证证据

| 门禁 | 结果 |
|---|---|
| 原始来源 | 269409 字节；SHA-256 `22428990EDB941761D5EFE41B7ED9FB52E1979EA537431BFAF2FC9D7750B627F`；artifact-tool 与生产只读解析器均核对冻结 cells |
| 规则/源/金标定向测试 | `tests/scoring` `29/29`；28 条自然语言金标、0–4 完整 DSL、规则全定义哈希、真正独立的输入规范化/双算、漂移和 Evidence 1:1 均覆盖 |
| migration | 已应用 0003 保持无 diff；受控测试库 `0004 → 0003 → 0004`；current=`0004_task005b_scoring_hardening (head)`；`alembic check` 无漂移 |
| 真实 PostgreSQL 全量 | `472/472`；定向 `47/47`；包含 formal 评分闭环、Provider 伪造 ScoreResult 拒绝、七工具 gateway、权威来源 scope、并发幂等 winner、tenant/scope/密级反向降级、不可变和 Evidence 外键 |
| 默认后端全量 | `419 passed, 53 skipped`；只跳过显式 PostgreSQL 用例，默认 profile 不建立数据库或外部网络连接；既有 API 回归 `177/177` |
| Ruff / mypy | 全仓通过；mypy 覆盖 110 个源文件 |
| Web | OpenAPI 漂移门禁、ESLint、Vitest `36/36`、production build 全部通过 |
| Playwright | 显式 scoring profile + 真实 PostgreSQL 强制自启动 `8/8`；覆盖 202/SSE/polling、刷新、API 重启、评分、对比、不可评分、桌面/平板/移动和凭据隔离 |
| 安全与只读 | 跟踪凭据、私钥、个人绝对路径、`.env`、运行截图均为 0；源文件哈希/大小不变；`knowledge_research` HEAD 与两处既有修改指纹不变；未访问 Dify/外网，未启动 TASK-005C |

实现提交：`3bca1af`、`bf7336a`；remediation 提交：`31c5b40`。完整 Review 范围：`8e756fd..HEAD`。

## 独立复审 findings 与处置（2026-08-07 至 2026-08-10）

已关闭全部已知 P1/P2：

- 不原地修改已应用 revision：0003 恢复为已提交历史，新增 0004 承担严格 publication/executable 矩阵和 scoring source/result 反向 clearance 防护，且 downgrade 恢复 0003 的旧约束与触发器函数。
- Provider/Gateway 不再产生或持久化 ScoreResult，只提交受限的评分请求；服务端从 PostgreSQL 权威 source/rule/measurement 重建、双算、绑定并持久化结果。
- AG23 DSL 覆盖 `0/1→100` 至 `4→70`；规则哈希绑定完整 DSL、来源定位、原文、单元格和版本；第二套计算为独立分支实现，分歧失败关闭。
- Evidence 必须与 ScoreItem 精确 1:1，并按批准 measurement identity 固定映射到 X23/Y23 等单元格；交换 measurement、locator、source、rule 或身份均被契约拒绝。
- scoring profile 必须显式配置权威来源 scope/classification；来源 seed、会话和结果继承同一绑定，跨 scope、密级升级与 scope clearance 反向降级均失败关闭。
- 同 result ID 不同内容返回 `IDEMPOTENCY_CONFLICT`；并发相同请求通过 savepoint 和 winner 重读返回同一已提交结果，Evidence 不重复。
- seed 重放严格比较 source、rule 状态/哈希/DSL/原文和 measurements；`context_read` 非法 intent/view 组合返回契约化 `insufficient`，不再逃逸 500。

修复后已执行 Ruff、mypy、默认/真实 PostgreSQL 全量、migration 往返、OpenAPI、前端和强制自启动 Playwright。

## 最终独立复审（2026-08-10）

- 独立复审范围：`95d47c1..6c401e2`，同时核对完整 TASK-005B 范围 `8e756fd..6c401e2`。
- 上一轮 3 个 P1、2 个 P2 已全部关闭；最终未发现新增 P0–P2。
- 主审独立复跑：`uv sync --frozen`、全仓 Ruff、110 个源文件 mypy、默认 pytest `419 passed / 53 skipped`、真实 PostgreSQL pytest `472/472`、评分/API/工具定向 `67/67`。
- 主审独立执行 `0004 -> 0003 -> 0004` migration 往返及 `alembic check`，最终位于 `0004_task005b_scoring_hardening (head)` 且无 Schema 漂移。
- 前端契约、lint、Vitest `36/36`、production build 与强制自启动 Playwright `8/8` 通过；人工复核桌面和移动端正式结果卡，无测试/Fake/Demo 产品标识、无基础档位冒充最终分数。
- 未访问 Dify 或外网；未读取或输出环境配置内容；原始来源、`knowledge_research/` 和任务开始前既有未跟踪目录保持不变。

结论：TASK-005B 通过独立 Review，状态更新为 `done`。下一任务为 TASK-005C 正式 Dify Chatflow 编排、HTTPS 七工具接入与端到端验收。

## Review 提示词

> Review TASK-005B。只审查，不修改代码。请完整读取治理文件、ADR-0008、TASK-005B 和完整任务 diff；复跑源漂移、DSL/双算、真实 PostgreSQL migration/repository、金标、formal API/Web 和强制自启动 Playwright。重点检查基础档位是否被误称为完整/最终评分、AI23 是否被错误执行、缺失变量是否被默认为零、>4 是否被保底、来源与 Evidence 是否精确、租户/scope/密级/幂等/不可变是否成立、默认 profile 是否零 DB/零外网，以及界面是否达到正式领导演示质量，按 P0-P3 输出 findings。

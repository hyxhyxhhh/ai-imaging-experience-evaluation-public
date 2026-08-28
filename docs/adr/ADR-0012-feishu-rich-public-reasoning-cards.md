# ADR-0012 飞书富展示与公开推理轨迹

状态：accepted
日期：2026-08-14
决策人：项目负责人/用户
关联任务：`TASK-011E`
冻结基线：`a752d2f0b9d474e5a9fd16432072cd5d9ec00faa`（包含 TASK-011D Round 2 最新独立 Review 通过代码与文档清理）

## 背景

TASK-011A 已建立飞书 JSON 2.0 单卡更新、30KB、幂等和公开结果投影边界；TASK-011D 冻结三源智能回答。
项目负责人进一步要求飞书端不能只给结论：默认展示可公开、可核验、可持久化的分析过程，并在结构化数据确实
有助于理解时使用表格或图表。该要求不能通过暴露模型隐藏 chain-of-thought、Provider 私有字段或任意卡片 JSON
实现。

## 决策

1. 该能力不作为历史 `TASK-011B` addendum。`TASK-011B` 已专用于本机 public-S1 principal bootstrap；富展示
   作为依赖 TASK-011A 与 TASK-011D 的独立后继切片 `TASK-011E`，使用独立契约、分支、Review 和回滚门禁。
2. 每个最终飞书回答默认包含“分析过程”区域。它是服务端可持久化、可审计的 public reasoning trace / decision
   rationale，说明问题拆解、三源检索状态和支持点、证据比较、事实/推断/假设/建议、备选解释及排除理由、结论
   形成、不确定性和下一步验证。简单题仍先直答，再展示有价值的简明过程；复杂题按证据复杂度展开，不采用固定
   五段式，也不得用一句“综合判断”代替分析。
3. 每个公开推导项必须声明语义类型和公开依据。事实必须绑定当前 turn 的已验证 evidence/tool fact；推断、假设、
   排除项和建议必须列出公开依据或显式的专业判断方法、可证伪条件与验证动作。三源摘要由服务端从已验证来源状态、
   Citation 和公开摘要重建，模型不得伪造来源、URL、resultRef、collectionRef 或工具事实。
4. 模型只允许返回版本化、无 locator 的 `public-reasoning-draft.v1` 语义字段和当前 turn evidence ID。模型不得返回
   任意 `card JSON`、`chart_spec`、飞书组件、样式、动作、URL 或 Provider 原始数据。服务端 exact-bind 后生成
   `public-reasoning-trace.v1`，再从受控公开字段生成 `feishu-rich-card-projection.v2`。
5. 飞书展示采用渐进增强：自然语言/Markdown 始终可用；二维结构数据优先 Markdown 表格；只有服务端 capability
   已技术验证且能改善可读性时才使用受控原生 table；柱状图/折线图仅在组件与客户端兼容验证通过后启用。评分比较
   的雷达图保持 `candidate_disabled`，须另有技术验证和相同量纲/尺度等语义门禁后才能启用。
6. 原生 table/chart 只接收服务端类型化 DTO。行列、系列、数据点、单位、有限数值、类型、来源绑定和最终 wire
   JSON `<=30KB` 均须白名单校验。组件无效、超限、未验证或客户端不兼容时，确定性降级为 Markdown 表格，再降级
   为自然语言/Markdown；降级不得丢失主回答、公开分析过程、三源状态、不确定性和下一步验证。
7. 继续复用 TASK-011A 的稳定 card UUID、同一卡片 patch、PostgreSQL delivery 和审计事实。客户端声明、模型输出或
   用户文本均不得开启 table/chart capability。新投影失败可回滚到 `feishu-public-card.v1`，不得重复创建卡片或重跑
   Dify、三源检索、评分和正式业务工具。
8. 禁止输出、索取、保存或审计隐藏 chain-of-thought、system/developer prompt、`agent_thought`、逐 token 内部推理、
   Provider 原始正文、私有工具原文或受限资料。公开推理轨迹是面向用户的解释性业务产物，不是隐藏思维链转储。
9. 服务端 canonical public trace 作为 PostgreSQL 事实按 tenant/conversation/owner/scope/turn/snapshot/digest 绑定并
   幂等持久化；读取必须重新执行当前权限校验。拒绝、降级和 capability 审计只保存版本、固定事件码、计数和
   服务端摘要，不保存模型 draft、用户消息正文、Provider/raw 工具正文或最终 wire card payload。
10. 飞书 JSON 2.0 富组件能力按官方平台约束收紧：目标客户端必须为 7.20 或以上；共享卡必须设置
    `update_multi=true`，同卡更新仅在创建后 14 天窗口内有效。平台不提供可依赖的全局 `fallback`，因此服务端必须
    在发送前预生成同事实 Markdown/v1 降级投影，不能把降级责任交给客户端。未知 JSON 属性、越界组件、过期更新
    和未开启共享更新均 fail closed，不新发第二张结果卡补偿。
11. 原生 table 只能位于卡片根层级、不得嵌套或承载嵌套组件，每卡最多 5 个、`page_size` 只能为 1..10；Markdown
    富文本单组件最多 4 个表格，单表最多显示 5 行后分页且不能控制列宽；chart 每卡最多 5 个。所有 `element_id`
    必须以字母开头、全卡唯一且不超过 20 个字符。CardKit 同卡流式更新必须合并，绝不超过每卡每秒 10 次。

## 影响

- 新增公开推理草稿、PostgreSQL 服务端绑定轨迹、最小化审计、受控展示块和飞书 v2 投影契约；v1 保持回滚兼容。
- 新增投影/渲染/降级/兼容矩阵测试；默认测试继续零飞书网络。
- TASK-011D 的回答事实、Citation、权限和 snapshot 仍是输入边界；TASK-011E 不改评分、知识库、外部搜索或报告事实。
- 项目负责人已于 2026-08-14 授权受控浏览器调研、最小应用身份权限开通与未发布草稿配置；该授权不等于仓库实现
  验收、真实消息发送或生产发布。任何正式发布仍须通过 TASK-011E 实现、独立 Review 和受控 Round 2 门禁。

## 回滚

关闭 `feishu_rich_public_reasoning_v2`，恢复 `feishu-public-card.v1` projector/renderer，并继续 patch 已绑定的同一卡片。
保留已持久化公开轨迹和脱敏降级审计，不删除会话、结果、Citation、delivery 或评分事实。

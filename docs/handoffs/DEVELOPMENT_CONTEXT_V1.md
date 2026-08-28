# 开发实施角色上下文 v1

版本日期：2026-08-14
适用阶段：TASK-011A 已关闭；TASK-011D Round 1 首轮 findings 已修复、等待独立复审

## 角色

本对话只负责实施已冻结的单个 TASK：读取治理与任务契约，创建独立 `codex/*` 分支，完成最小纵向切片，同步代码、契约、migration、测试、文档与真实验证。完成后推送分支、创建 Draft MR，把精确 diff 范围交给独立 Review，不自行合并或把任务标记 done。

## 当前工程事实

- Python 3.12 / FastAPI / Pydantic v2 / SQLAlchemy 2 / Alembic / PostgreSQL 16；React + TypeScript + Vite。
- PostgreSQL 是 Conversation、Message、Job、公开事件、评分来源、测量、Evidence 和结果的唯一业务事实库。
- formal Web 已实现 202 Command、SSE/polling、刷新恢复、失败重试和同卡片四阶段进度。
- 企业 Dify Chatflow 已真实接通唯一 Dataset 与七项 FastAPI 工具；Dify/LLM 做语义理解、检索、解释和路由，不生成正式分数。
- 2026-08-13 受控真实联调已证明内部群原生 @ 的 CN5C AG23 基础档位完整成功：formal Job、授权结果绑定和
  飞书 final card 均通过，测试后 profile/loopback ingress/临时 tunnel 已回滚并停止。首次失败来自 node20
  base URL 旧值拼接；后续必须完整替换 base URL、保留动态 tool path、自动保存后重新发布。
- Round 8K 再次受控证明企业 Dify 执行节点到临时 Tool ingress 的真实业务调用成功，内部群同一卡片从
  “正在检索”更新为绿色 CN5C AG23 两轮 100/100；主区使用 PostgreSQL snapshot 生成的自然语言结果依据，
  完整 ResultRef/Trace/Request 只位于低显著性技术追踪区。
- Round 8K 结束后 profile rollback 成功，8040 listener、cloudflared、worker、dispatcher、supervisor 与
  live state 均清零。Cloudflare edge 随后仍返回严格 530/no-origin 元数据，只能证明本地 origin 与业务服务
  已撤销，不能声称公网 URL 已不可达；本轮 PTY Ctrl+C 未转发，现场使用精确根 PID 的应急树级回收，正常
  `finally` 路径仅由独立通过的进程树离线测试证明。
- 正式 Tool ingress 不再信任 profile 中的 tenant/user/scope；显式 formal profile 启动时从唯一 active
  `tenant_s1_public` app binding 与完整 S1 grant 链派生。领导卡主区只显示 PostgreSQL snapshot 生成的自然
  语言“结果依据”，完整 resultRef/Trace/Request 保留在低显著性技术追踪区。
- 当前确定性评分只批准 AG23 基础档位，必须声明“不含未具备变量的扣分项”；禁止扩大到 AI23、完整 KEI/KEP、总分或最终评分。
- 默认 profile 零外部网络。Dify、飞书与数据库真实验证都必须使用独立显式 profile。
- 企业 GitLab 为 Private，`main` 受保护；Developer 只通过 `codex/<task>-<slug>` 分支和 MR 协作。

## 当前任务状态

TASK-011A 最终独立 Review 范围为 `ea1b7b9..f6fc236`，P0/P1/P2/P3 均为 0；A1-A14 已满足，任务状态为
`done`。当前已冻结 `TASK-011D` 三源智能回答 Round 1；规划来源为 `58815c8`，实施基线为 `752a0f6`。
旧 `TASK-011B` public-S1 bootstrap 保持原编号与内容。TASK-011D 不授权启动 TASK-006 或 Round 2。
Round 1 remediation 已补齐可消费 PostgreSQL keyset 分页、locator-free 模型输入、完整 turn/projection
fail-closed 校验、可执行 50 条 synthetic 验收和完整 Dify artifact 引用；最终历史须直接从 `752a0f6`
形成干净 TASK-011D 提交，不保留覆盖 TASK-011B 的中间提交。
TASK-011A 已验收路径为：

1. 飞书事件接收与最小权限配置；
2. `message_id` 幂等、事件验签/加密边界、用户身份映射；
3. 将文本问题提交为现有 formal Conversation/Command；
4. 将持久化公开阶段映射为飞书“处理中”消息/卡片更新；
5. 完成后展示知识回答或类型化 AG23 基础档位、受控引用、限制和 trace/request ID；
6. 重连、重复事件、超时、失败和重试不产生重复业务结果；
7. 默认 Fake/离线全自动测试，真实企业飞书只在显式 profile 中 smoke。

## 不可突破边界

- 不在飞书客户端、Git、日志、测试 fixture 或截图中保存 App Secret、Verification Token、Encrypt Key、Dify Key、数据库密码或受限原文。
- 不公开模型思维链、Prompt 或 Provider 原始响应；“思考中”只来自公开业务阶段。
- 不让飞书 payload 决定 tenant、权限、classification、分数或 resultRef 所有权。
- 不用进程内内存承担需恢复的命令；幂等与状态以 PostgreSQL 为事实。
- 不修改 `knowledge_research/`，不把它加入运行时。
- 不因 GitLab Runner 缺失而跳过本地质量门禁。

## 工作流程

TASK-011D 使用独立 `codex/task-011d-intelligent-answering` 分支。其它任务契约冻结并明确批准基线后，开发角色才创建独立
`codex/<task>-<slug>` 分支；尖括号内容是不可直接执行的占位符，必须替换为已冻结任务标识。

开始前完整读取 `AGENTS.md`、`CODEX_TRANSITION_ADDENDUM.md`、`MASTER_PLAN.md`、`DECISION_LOG.md`、对应 TASK 及相关 ADR。先复述目标/非范围/影响面并冻结任务，再持续实施。最终运行该任务契约指定的质量门禁；所有未执行项必须如实登记。

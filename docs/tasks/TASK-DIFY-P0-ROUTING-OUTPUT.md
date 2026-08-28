# TASK-DIFY-P0-ROUTING-OUTPUT — 正式输出稳定性与 meta/help 路由

状态：completed

## 目标

在不放宽 `formal-chat-output.v1`、不修改数据库 Schema、UoW、幂等或 fencing 的前提下：

1. node12 按正式 intent 确定性映射成功态 `uiView`；
2. 助手身份、能力和使用帮助问题绕过 RAG，返回固定受控说明；
3. 发布企业 Dify Chatflow，并由真实飞书单聊、群聊验证企业链路。

## 冻结语义

- `general_qa + ok -> text`；`rule_query + ok -> rule_answer`；其它知识终态使用 `text`。
- meta/help 只是 Dify 内部 `route=meta_help`，公开正式 intent 继续为 `general_qa`，不扩展 Runtime 枚举。
- meta/help 仅命中仓库冻结的规范化精确问题集合；业务事实、标准、定义、解释和分析继续进入正式知识分支。
- meta/help 固定回答不携带 Citation、resultRef 或业务事实，不访问 Dataset。

## 非范围

- 不调整知识 Prompt、检索 Top-K、回答长度或 Dataset。
- 不放宽 Runtime 正式知识校验，不修改数据库 Schema、事务、幂等、lease/fencing 或 PaaS
  基础架构。仅允许精确 meta/help 问法 + 固定受控回答的无 Citation 合同；其它
  `general_qa` 仍 fail closed 要求审批 Citation。
- 不进入 Production。

## 验收

- node02、node12、node80 artifact 与蓝图有可执行离线契约测试。
- “你是谁”“你能做什么”“怎么使用这个助手”“你可以回答哪些问题”均走 meta/help；业务问题仍走 RAG。
- 五条冻结真实问题不出现 `DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED`。
- 飞书单聊与群聊各至少一条真实 PASS，事实链继续经过 PaaS、公司 MySQL、Dify 和 delivery。

## 2026-08-21 实施证据

- node02、node12、node80 已从仓库同源 artifact 写回企业 Dify 并发布。
- 发布前草稿预览：
  - `turn-p0-preview-002`：meta/help，`general_qa/ok/text`，固定受控回答；
  - `turn-p0-preview-003`：业务知识 `general_qa/ok/text`；
  - `turn-p0-preview-004`：精确标准 `rule_query/ok/rule_answer`。
- 离线契约与受影响 API/Feishu 测试：`229 passed`；本地 MySQL Dify/Feishu Repository：
  `17 passed`；`ruff check .`、修改文件 `ruff format --check`、`mypy src`、
  `git diff --check` 通过。
- 本机受控 PostgreSQL 服务当前未监听，相关真实 PG regression 未执行成功；本次变更不涉及 PG Runtime、
  migration 或 Repository。真实飞书单聊/群聊仍为最终关闭门禁。

## 2026-08-21 真实回归诊断与 Runtime 门禁对齐

- 公司 MySQL 只读事实：核心目标 `general_qa/ok/text` 与精确标准
  `rule_query/ok/rule_answer` 均完成；发布后的 node12 映射不再触发 envelope validation。
- meta/help 已由 Dify 正确输出 `general_qa/ok/text` 且无 Dataset Citation，但原 Runtime 把所有
  `general_qa/ok` 都视为知识答案，真实 Job 因 `DIFY_CITATION_REQUIRED` 失败。Runtime 现只对
  仓库冻结的精确问法、精确固定回答、空 Citation/resultRef/contextUpdates 放行；任一字段漂移或
  携带检索来源仍 fail closed。
- 解释型真实问题在 Dify 正式检索后、知识模型启动前触发 `DIFY_STREAM_LIMIT_EXCEEDED`；Dify
  Trace 显示 4 条来源、耗时 0、Token 0、无最终 envelope。正式 SSE 总响应仍限制 8 MB，单个
  私有 `node_finished` 事件上限由 1 MB 调整为 4 MB；公开 envelope 继续限制 12 KB。
- 离线 Dify adapter/artifact 回归 `145 passed`，受影响 Formal/Feishu/API 回归
  `167 passed, 20 skipped`（仅因本机 PostgreSQL 未监听），本地 MySQL Formal/Dify/Feishu
  `24 passed`。真实 PaaS 发布与飞书复验仍待完成。

## 2026-08-21 PaaS 与真实飞书关闭证据

- 非生产 PaaS 最终部署 commit 为 `a76b062`；流水线、镜像构建、GitOps 更新和滚动发布成功。
  `/actuator/health`、`/actuator/health/liveness`、`/actuator/health/readiness` 均为 HTTP 200，
  readiness 明确报告 MySQL Runtime 可用、migration current、Provider ready、worker running。
- Dify `message_end` 可能回显同一 Provider conversation 的历史检索元数据。正式 Adapter 仍先验证
  这些资源均属于批准 Dataset，再仅对精确 meta/help 问法清空引用；普通知识回答的 Citation 门禁
  完全不变。
- 真实链路进一步暴露持久化合同仍把所有 `general_qa/ok` 强制当作 RAG 知识答案。最终修复只允许
  `general_qa/ok/text`、固定 `META_HELP_ANSWER`、空 Citation/resultRef/contextUpdates 的精确组合；
  固定文案发生任意漂移或换成 `rule_query` 时，持久化合同继续 fail closed。meta/help 不生成虚假的
  `approved_knowledge` 或 `controlled_status` 分析摘要。
- 飞书真实私聊“你是谁”：ingress accepted，Job succeeded，Dify turn completed，固定回答哈希一致，
  Citation 0，assistant message 1，delivery 1，delivery attempt 1；事实写入公司 MySQL 正式
  `imaging_ai_*` 对象。
- 飞书真实群聊解释型问题：@mention 后 ingress accepted，`general_qa/ok/text`，正式 Citation 2，
  Job succeeded，Dify turn completed，assistant message 1，delivery 1。两个成功 attempt 分别为
  `initial_reply_and_card` 与 `update_card`，不是重复最终发送；群聊与私聊 conversation 相互隔离。
- 最终受影响 Adapter/artifact/persistence/MySQL Runtime 回归 `173 passed`，PaaS launcher、部署、
  health/security 与 dist 回归 `13 passed`；`ruff check .`、修改文件 `ruff format --check`、
  `mypy src`、`git diff --check` 均通过。受控 PostgreSQL profile 仍因本机服务未监听而在 fixture
  建连阶段失败，未把连接失败或 skipped 计为通过；本次未修改 PostgreSQL Repository 或 migration。
  真实请求不再出现
  `DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED`、`DIFY_FORMAL_OUTPUT_SHAPE_INVALID` 或
  `DIFY_STREAM_LIMIT_EXCEEDED`。

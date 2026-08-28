# AI 赋能影像体验评测项目 API/工具申请简表

文档版本：v1.5  
日期：2026-08-03  
用途：供主管确认首期服务和开发工具。

## 一、首期申请

| 选项 | 服务 | 用途 |
|---|---|---|
| A | 公司 TranAI Web 对话大模型 API | Web 对话、规则问答、报告草稿和 Agent 推理 |
| B | 阿里云 Document Mind + OpenSearch 文档处理 API | 特定格式文件解析、语义切片和质量对比验证 |
| C | 公司研测 AI 知识库建设服务 | 通用知识文档接入、向量化、全文/向量检索和统一查询 |
| D | 公司 Dify 平台 | 建立唯一 Dataset、配置多个 Agent、提供基础问答 Demo 和后续 Agent API |

第一周首要申请：D + A。D 用于唯一 Dataset 和 `basic_qa` Agent；A 用于 FastAPI 后续自然语言意图解析及 Agent 扩展。B 和 C 暂不作为第一周必需依赖，保留为后续评估或降级方案。

## 二、开发工具

申请公司 Cursor 企业账号或报销额度，用于主要编码、调试、测试和文档实现。项目不申请 Claude API Token；Cursor 账号与 Web 对话模型 API 配额分开管理。

## 三、需要平台提供的信息

- TranAI：API Key、可用模型名称、并发/Token 配额，以及开发/测试环境调用方式。
- Dify：Workspace/应用权限、唯一 Dataset 创建权限、Dataset ID、各 Agent 应用 ID、Service API 地址、API Key、流式响应格式、引用返回格式和数据保留/删除策略。
- 研测 AI 知识库：知识库创建权限、统一查询 API 地址、鉴权方式、Agent 标识和返回证据定位格式。
- 如申请 B：Document Mind/OpenSearch 的 Endpoint、账号、配额和数据保留/删除策略。

## 四、统一要求

- API Key 只保存在 FastAPI 服务端，前端不得直接调用。
- 申请开发、测试、生产隔离的凭据或配额。
- 明确数据是否用于训练、保留多久、能否删除、处理 Region 和网络白名单。
- 模型只负责回答和候选分析；正式评分、证据和报告发布由项目规则与人工审批决定。

## 五、审批

| 项目 | 结果 |
|---|---|
| A TranAI Web 对话 API | [ ] 同意 [ ] 不同意 |
| B Document Mind/OpenSearch | [ ] 同意 [ ] 不同意 |
| C 研测 AI 知识库服务 | [ ] 同意 [ ] 不同意 |
| D 公司 Dify 平台 | [ ] 同意 [ ] 不同意 |
| Cursor 企业账号/报销额度 | [ ] 同意 [ ] 不同意 |
| 主管/审批人 |  |
| 日期 |  |

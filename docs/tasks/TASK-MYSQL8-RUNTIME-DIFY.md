# TASK-MYSQL8-RUNTIME-DIFY — formal Dify turn repository

状态：in_progress

## 冻结的 PostgreSQL Runtime 语义

当前正式 Runtime 只有 `dify_orchestration_turns`，而不是独立的 provider
conversation/request/result 表。它以 job id 为 turn id，绑定 tenant、owner、scope、
conversation、user/assistant message，并允许 `pending → dispatching → completed|failed`。
`(tenant_id, turn_ref)` 与非空 `(tenant_id, provider_message_id)` 唯一；provider
conversation 首次完成后固定为同一 owner/conversation/conversation_ref。结果绑定和
run-status job 绑定互斥，且均只允许 dispatching 状态写入。

证据：`migrations/versions/0005_task005c_dify_turn_binding.py`、
`0006_task005c_run_status_and_provider_task.py`、
`src/database/dify_turn_repository.py`、
`tests/database/test_dify_formal_turn_binding.py`。

## 范围与边界

MySQL 只创建正式 `imaging_ai_dify_orchestration_turns`、
`imaging_ai_dify_provider_guards`，以及其 procedure/trigger/index；全部关联到
`imaging_ai_*` 基础和 scoring 表。写入通过 definer procedures，runtime 仅 SELECT +
EXECUTE。外部 Dify API 不属于 procedure 或可自动重试事务。

不修改 PostgreSQL historical migrations；不连接公司 MySQL；不进入 Feishu/PaaS/UAT。

## 已记录的未落地详细设计能力

本任务不新建 PostgreSQL 当前没有的 Dify request、provider binding、retry 或 lease
实体。完整外部请求重试/Provider 网络协商不是当前 `SqlAlchemyDifyTurnRepository`
事实；若要纳入 parity，须先扩展 PostgreSQL Runtime 并获得业务/架构批准。

## 本地实施与证据（2026-08-19）

- Revision `0006_runtime_dify_turns` 新增
  `imaging_ai_dify_orchestration_turns` 和
  `imaging_ai_dify_provider_guards`。它们只引用正式 `imaging_ai_*` 父表；不引用
  `phase*` 或 `mysql_poc*` 表。
- 写入入口为 `imaging_ai_dify_register_turn`、`...begin_dispatch`、
  `...bind_result`、`...bind_run_status`、`...complete` 和 `...fail`。
  全部为 `SQL SECURITY DEFINER`；turn 三类 DML gate、conversation parent drift gate、
  message/job bound-parent immutable gate 已纳入 lineage。
- 新建本机隔离空库，`empty → head` 成功。基础、scoring 和 Dify 连续回归为
  `20 passed`；Dify 专项为 `3 passed`。runtime 账号只由 SELECT + EXECUTE 完成写入，
  对 turn 的直接 INSERT/UPDATE/DELETE 均被真实拒绝。
- PostgreSQL `tests/database/test_dify_formal_turn_binding.py` 在当前 checkpoint
  可重复得到 `19 passed, 1 failed`：
  `test_non_ok_result_ref_must_bind_current_formal_turn` 期待 `failed`，实际得到
  `dead`。`cb139939` 中测试与 dispatcher 代码已具有相同行为，且本任务未修改
  PostgreSQL 代码或 historical migrations。因此这是既有 PostgreSQL Runtime 回归，
  不是 MySQL Dify change 引入；在它恢复前不得标记完整 PostgreSQL/MySQL Dify 双跑。

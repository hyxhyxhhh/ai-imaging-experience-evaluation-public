# TASK-011B 本机测试库飞书公开 S1 principal bootstrap

状态：in_progress（离线实现与独立 Review 已完成；真实 PostgreSQL bootstrap 尚未执行）

- 日期：2026-08-12
- 实施分支：`codex/task-011a-feishu-mvp`
- 基线：`13ceba2`
- 父任务：`TASK-011A`
- 决策：`DEC-017`

## 已批准业务事实

同一企业租户内所有员工可查看公开 S1 知识问答与已批准 AG23 基础档位。该批准不授权 S2+、受限原文、
未批准评分、评分/报告发布、权限管理或其它管理操作。飞书 public audience 复用一个受控 S1 principal；不为
每位外部员工创建内部 `UserRow`，单聊 Conversation 仍按外部 sender/chat 隔离。

真实只读诊断显示固定本机测试库当前 active tenant、user、S1 scope 与 valid S1 principal 均为 0，导致
TASK-011A finalize 固定返回 target missing。现有 `LocalMvpBootstrapSpec` 及其 S2 principal 保持原样，禁止
改写、复制、降级或借用。本任务是 TASK-011A 真实 finalize 的受控本地治理前置，不是 production directory
同步或生产租户初始化。

## 目标与范围

- 新增无参数、默认不运行的固定 CLI，仅通过现有 `Task003ProfileResolver` 与
  `load_task003_allowed_environment` 安全读取 TASK-003 allowlist；调用者不能传 profile 路径、DSN、role 或
  数据库环境覆盖。
- 只允许既有 TASK-011A 目标规则验证通过的 `127.0.0.1/imaging_business_test`；Windows 在任何 coroutine 与
  `asyncio.run` 前安装 Selector policy，非 Windows 保持默认。
- 在一个数据库事务中 create-once/exact-replay/mismatch-fail-closed 创建独立 synthetic tenant、user、role、
  S1 scope 与 grant。固定业务 key 与 stable UUID 必须和 local-MVP key 空间分离；目标核验后、lookup/mutation
  前取得固定 transaction advisory lock，使并发首次执行串行化并在同一事务内重读为 exact replay。
- 创建前按 id 与业务唯一键完整检查五类行：全无才创建；全部字段精确一致才 replay；部分存在、重复、冲突或
  漂移一律失败并零写入。
- mutation 前在同一事务核对 `current_database()` 与 `host(inet_server_addr())`；创建/复用后在同一事务调用
  既有全局 S1 target repository，复用共享 `resolve_current_s1_authorization`，证明 distinct
  `(tenant_id,user_id,permission_scope_id)` 恰好一个且角色/ID 与本任务目标一致后才提交。
- CLI 只输出 `FEISHU_PUBLIC_S1_BOOTSTRAPPED`、`FEISHU_PUBLIC_S1_REPLAYED` 或
  `FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED`；异常、路径、DSN、role、名称和 UUID 均不得输出。

## 非范围

- 不读取或修改 `.env.task011a.local`、onboarding generation、challenge、外部飞书 ID 或当前 CAPTURED 状态。
- 不执行真实 PostgreSQL/bootstrap、飞书/Dify 网络、SDK、finalize、provision、worker 或外部配置修改。
- 不新增 migration，不改变模型、runtime grant、生产 worker、formal/评分/Dify/Web 行为。
- 不修改或复用现有 local-MVP S2 principal，不创建 S2+ scope，不授权受限资料、正式评分或报告发布。
- 不做 production tenant directory 同步，不按员工批量创建内部用户或角色。

## 冻结数据语义

- 固定 tenant/user/role/scope/grant 均使用 TASK-011B 独立 key 与 `stable_local_id` 派生 UUID。
- tenant、user、role、scope、grant 均为 active；scope clearance 精确 `S1`、无到期时间，语义只标记
  `public-knowledge-qa` 与 `ag23-base-tier`。
- grant 只连接该 tenant/user/role/scope；固定 role 只表达公开 S1 viewer，不表达发布或管理权限。
- replay 必须逐字段精确；任何相同 id/key 下的不同 name/status/tenant/scope/有效期/数组或 grant tuple 均失败。

## 验收与必测

1. 固定 CLI 无参数；TASK-003 exact resolver/allowlist 被复用，ambient DB/profile 参数不能覆盖，输出只含固定码。
2. Windows policy 在 async runner 前安装；非 Windows 不安装；缺失或设置失败固定关闭且不创建 coroutine。
3. 正确 database/loopback 才能进入 lookup/mutation；错误库、非回环、掩码/空地址与 SQL 异常均在写入前失败。
4. 全无创建成功；全精确 replay；部分存在、重复或任一字段 mismatch 整体回滚。
5. 现有无关 S2 principal 完全不变；全局零→创建后唯一成功，多有效 S1、授权 evaluator 拒绝、非 S1、过期或
   inactive 候选不能冒充本任务目标。
6. flush、全局 resolver 或 commit 任一步失败均回滚，不留下半成品；成功结果对象、异常和 CLI 不泄露内部值。
7. Ruff、`mypy .`、定向与默认全量 pytest、`git diff --check`、UTF-8/BOM/敏感新增行扫描通过。

## 回滚

本轮代码回滚只移除显式 CLI 与 bootstrap 模块，不触碰任何数据库事实。后续受控真实执行若需业务数据回滚，
必须新建独立治理任务，在 worker/outbound 停止且 TASK-011A mapping 未 provision 的维护窗口中按精确固定 ID
核验后处理；本 CLI 不提供 delete/disable/update。TASK-011A 不得因 bootstrap 代码存在而标记完成。

## 实施与验证证据

- 新增 `database.feishu_public_s1_bootstrap`：固定 key/stable UUID 与 local-MVP 分离；同一事务按
  actual database/address → transaction advisory lock → 五类行全无/全精确 → flush → 既有全局唯一 S1
  repository/共享授权 evaluator → commit 的顺序执行。partial/mismatch/重复、额外角色、零/多候选或任一 SQL
  失败均回滚；
- 新增无参数 `scripts/bootstrap_feishu_public_s1.py`，只调用既有 TASK-003 resolver/allowlist 并只使用 migration
  target。Windows Selector policy 在 coroutine 前安装，非 Windows 不改 policy；CLI 只返回三个固定 code；
- TASK-011B 新增定向：exit 0，`35 passed`；合并既有 authorization/onboarding target/profile 边界定向：exit 0，
  `101 passed, 1 skipped`，skip 为当前 Windows 无符号链接创建权限；
- `uv --cache-dir <workspace-cache> run --no-sync ruff check .`：exit 0；
  `uv --cache-dir <workspace-cache> run --no-sync mypy .`：exit 0，`193 source files`；默认离线全量
  `pytest -p no:cacheprovider` 使用独立 workspace basetemp：exit 0，`957 passed, 100 skipped`；
- 独立 Review 复核固定无参入口、TASK-003 exact resolver/allowlist、实际 DB/loopback 校验、事务 advisory
  lock、五类行 all-none/all-exact、全局唯一 S1 resolver 与共享 evaluator、S2 零修改、默认离线和固定输出，
  结论为 P0/P1/P2/P3 均为 0；独立复跑 Ruff 全仓、mypy `193 source files`、新增定向 `35 passed`、
  默认全量 `957 passed, 100 skipped` 与 `git diff --check` 均通过；
- 后续受控真实 rollback probe 在 bundle 全无的 create 路径发现 P1：无 ORM relationship 时一次 `add_all`/`flush`
  未保证 FK 写入顺序，首个 `PermissionScope` 写入被 tenant FK 拒绝；事务已回滚且数据库仍无 bundle。修复将
  create 路径明确分为 Tenant flush → User/Role/PermissionScope flush → UserRole flush，并增加各阶段失败整体
  rollback 的离线回归；修复后定向测试 exit 0，`25 passed`，Ruff 全仓与 mypy `193 source files` 均通过，
  默认离线全量 exit 0，`959 passed, 100 skipped`；本证据不表示真实 bootstrap 已完成；
- 本轮没有读取或搜索任何真实 profile/CAPTURED/private state/ID/消息/DSN/凭据，没有连接真实 PostgreSQL、
  飞书/Dify/SDK 或操作外部状态；上述均为 synthetic/Fake/SQL statement 证据，不能冒充真实 bootstrap。

# TASK-011C 飞书 15 分钟领导演示运维切片

状态：review（离线实现与自查完成；等待独立 Review 与受控真实复测）

- 日期：2026-08-13
- 实施分支：`codex/task-011a-feishu-mvp`
- 基线：`69c7a9a`
- 父任务：`TASK-011A`（已完成；本任务不回退其验收状态）
- 决策：沿用 `DEC-012`、`DEC-016`、`DEC-018`

## 背景与已知事实

受控只读证据表明，群内两条历史问题均已通过飞书入站、formal provider binding 与最终卡片投递，但当时
Job 以 `DIFY_FORMAL_OUTPUT_SHAPE_INVALID` 终结，企业 Dify 工具分支耗时与 token 计数均为零。后续页面
核验定位到 node20 的 base URL 带尾斜杠，而动态 `tool_path` 已带单个前导斜杠，组合成 host/path 边界双
斜杠；主 Review 已在企业页面完成无尾斜杠替换、独立 token 轮换、重新发布和 tunnel boundary verifier。
仓库实现不得重复访问或修改该外部状态，本任务也不把这次在线修正冒充新的真实飞书业务成功证据。

现有 FINALIZED onboarding profile 的 `FEISHU_CHALLENGE_WINDOW_SECONDS=300` 属于 predecessor 完整字节
hash。直接手改为 900 会正确触发 fail closed；现有 live E2E 领域契约已冻结 30..900 秒上限。本任务提供
固定 900 秒的新代次入口与一条命令的前台生命周期，不修改 FINALIZED predecessor。

## 目标与范围

1. 保留默认 `prepare-message-e2e` 的 300 秒行为；新增不接受任意 TTL 参数的固定
   `prepare-message-e2e-demo`，只生成 900 秒 direct/group challenge 代次。
2. 900 秒代次继续使用既有 ACL、O_EXCL lock、profile CAS、recovery journal 与 session-last commit；精确
   replay 不生成新 nonce、不延长窗口。rollback 必须把四个 predecessor challenge 字段（含 300 秒）逐字节
   恢复，并以原 FINALIZED profile hash 证明一致。
3. 新增固定 `run-demo-15m` 前台入口，顺序为：受控 Tool ingress/tunnel boundary 预检 →
   prepare-900 → 既有双 runtime supervisor → `finally` rollback。它不创建后台服务，继续由 owned process
   tree 持有 worker/dispatcher；正常、超时、异常与 Ctrl+C 都必须先完成有界树清理，再执行 rollback。
4. launcher 只输出固定 READY/STOPPED/FAILED 状态，不输出 challenge、路径、PID、环境值、URL、token、
   外部 ID 或业务内容。Tool ingress、quick tunnel 及企业 Dify node20 地址同步仍是一次性前置条件；launcher
   只验证既有受控边界，不创建 tunnel、不修改 Dify、不猜地址。
5. 在 tunnel verifier 冻结 URL 拼接规则：base URL 无尾斜杠；`tool_path` 有且仅有一个前导斜杠；组合结果
   除 `scheme://` 外不得包含 `//`。七工具白名单、正式输出 Schema、权限与评分边界保持不变。

## 非范围

- 不读取、输出、复制或提交任何真实 profile、密钥、URL、消息/聊天 ID、challenge、provider raw；不访问
  企业飞书/Dify 页面，不运行真实 PostgreSQL、SDK、worker、tunnel 或外部网络。
- 不修改 onboarding FINALIZED generation、数据库 schema、权限、formal API、评分规则、七工具白名单、
  Dify 正式输出契约或卡片业务事实。
- 不把 worker/dispatcher/tunnel/ingress 安装为后台常驻服务，不自动发布 Dify，不自动创建或猜测临时地址。

## 验收与必测

1. 默认入口仍生成 300 秒；固定 demo 入口只生成 900 秒，拒绝把已有 300 秒代次当作 demo replay。
2. demo session 绑定 900 秒、predecessor hash 不变；exact replay 不取新随机数；rollback 后 profile 字节及
   300 秒字段与 connection-smoke predecessor 完全一致。
3. 既有并发锁、profile-first/session-last 崩溃恢复、过期与旧代拒绝回归继续通过。
4. 一条命令严格按 preflight/prepare/run/rollback 顺序执行；prepare 或 run 的失败、异常与 Ctrl+C 都执行
   rollback，且 supervisor 的 owned-tree 清理契约不被旁路。
5. verifier 对合法 base/path 组合成功；尾斜杠、零/双前导斜杠及 host/path 双斜杠全部 fail closed。
6. 定向 pytest、Ruff、mypy、`git diff --check` 与敏感新增行扫描通过；默认测试零网络。

## 回滚

运行时回滚只允许固定 `rollback-message-e2e` 语义：关闭 outbound、恢复 connection-smoke 与原 300 秒字段、
删除短期私有 live generation，保留 PostgreSQL 业务事实与公开审计。单命令无论结果均在 `finally` 执行同一
回滚；若无法证明回滚完成，公开结果必须为 FAILED，operator 按既有 RUNBOOK 固定恢复入口处理，不手改 profile。

## 实施与验证证据

- `prepare-message-e2e` 继续固定 300 秒；新增固定 `prepare-message-e2e-demo` 只使用 900 秒。共享实现仍经
  connection-smoke evidence、FINALIZED generation、数据库 target、ACL/lock/CAS/recovery 与 session-last
  门禁；demo replay 额外核对 900 秒 session 与原 300 秒 predecessor，默认入口不能误重放 demo generation；
- 新增 `run-demo-15m`：使用固定 formal profile 静默执行现有 tunnel boundary verifier，随后在一个前台控制流
  中完成 prepare-900、既有双 runtime supervisor 与无条件 rollback。console 只输出固定 READY/STOPPED/FAILED；
  PASS 与 INCONCLUSIVE 保留既有退出码，任何 rollback 无法证明时强制 FAILED；
- tunnel verifier 的所有 live/stopped URL 拼接统一调用确定性边界：base URL 无尾斜杠、path 恰好一个前导
  斜杠且无内部 `//`/query/fragment，组合后只有 `scheme://` 可含双斜杠；七工具与 denied route 不变；
- 变更 Python 的 Ruff 定向及全仓 `ruff check .`：exit 0；正式 `mypy .`：exit 0，`208 source files`；
- live profile/E2E/tunnel verifier 定向：exit 0，`137 passed`；扩展 live verifier/tunnel 相关矩阵：exit 0，
  `196 passed, 1 deselected`。唯一 deselected 是未修改的 raw `subprocess.Popen` + `taskkill` fallback 测试，它在
  当前受限执行环境中返回 taskkill failure；本轮实际 launcher 复用的 Windows Job Object、根先退出与嵌套
  owned-tree 回归均在该矩阵通过，独立 Review 仍须在 host 权限下复跑该既有 fallback；
- `git diff --check`、UTF-8/BOM 与敏感新增行扫描通过；实现与测试没有加载 profile、数据库或网络，也没有
  输出真实 URL、token、challenge、ID、正文或 provider raw。真实飞书/Dify 业务复测由主 Review 单独执行。

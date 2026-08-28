# TASK-PAAS-MYSQL-RUNTIME 公司 PaaS MySQL Formal Runtime 部署

状态：in_progress

## 目标

以当前 worktree 的 MySQL Formal Runtime 为唯一代码真源，补齐最小 PaaS 启动与容器能力，
并在公司非生产 PaaS 环境验证：Feishu -> Python Formal Runtime -> 公司 MySQL -> Dify ->
公司 MySQL -> outbox/delivery -> Feishu。

## 冻结基线

- 正式 MySQL revision 固定为 `0029_feishu_conv_time`；部署任务不执行 migration、stamp、
  downgrade、清库或 schema 变更。
- API 使用当前 MySQL-backed Formal UoW 和 Dispatcher；Feishu worker 使用当前 MySQL
  inbound/outbound UoW。配置错误必须 fail closed，禁止 PostgreSQL fallback。
- Runtime 不调用 MySQL trigger/procedure；状态、幂等、lease/fencing 和 rollback 继续由
  Python transaction、锁、条件更新和原生约束保护。
- 公司共享库只允许访问本项目正式 `imaging_ai_*` 事实与
  `imaging_ai_runtime_alembic_version`。旧 Phase 2 与非项目对象只读核对、不得修改。

## 实施范围

1. PaaS FastAPI 入口与 `/actuator/health`、`/actuator/health/liveness`、
   `/actuator/health/readiness`；readiness 必须真实检查 Runtime、公司 MySQL revision、
   principal、Dify 以及同容器 Feishu worker 监督状态。
2. Linux/K8s launcher 在一个容器内监督 API（含正式 Dispatcher）和 Feishu worker；任一
   子进程意外退出即 fail closed。SIGTERM 有界停止两个子进程，持久 job/outbox/lease 支持重启恢复。
3. Python 3.12 Dockerfile、可重复 dist builder、`.dockerignore`、无 Secret 的 PaaS env
   模板和部署 runbook。容器启动命令必须是 Python，不使用 shell 作为入口。
4. 本地构建与受控启动验证后，仅在已确认属于本项目的公司测试 PaaS 资源中配置、发布和
   验证。不得访问 Production。

## 非范围与安全门禁

- 不恢复、合并或复制旧 PaaS worktree；不覆盖当前 MySQL/Dify/Feishu 实现。
- 不修改 PostgreSQL historical migrations 或 MySQL schema；不 reset、checkout、merge、
  rebase、push；不提交或回显 Secret。
- 不修改、删除、重启其他项目的 PaaS 应用、实例、配置、Secret、流水线或路由。资源归属
  不明确时停止。
- 登录/MFA、发布权限、网络白名单、Secret 缺失、用户真实飞书动作或共享资源风险是人工门禁。

## 验收

- PaaS API、Dispatcher、Feishu worker、outbox delivery 均运行；liveness/readiness 真实。
- SIGTERM、进程异常、MySQL/Dify 不可用和 migration 不一致不会伪报 READY；重启后持久事实恢复。
- 公司 MySQL revision 为 `0029_feishu_conv_time`，单聊、群聊各完成一次真实成功回答，并可
  追溯 ingress、conversation/message、job、Dify turn、outbox、delivery/attempt。
- callback 幂等、job claim/heartbeat/finish、lease/fencing、transaction rollback、失败
  fail-closed 与不重复投递保持原语义。
- Runtime/API/Feishu/Dify/MySQL 回归，以及 Ruff、format、mypy、dist/Docker build、
  `git diff --check` 全部通过；任务文档记录脱敏证据。

## 回滚

仅回滚本项目 PaaS 测试服务至上一部署版本或停止本项目实例；不回滚数据库 revision、不删除
正式事实、不触碰旧 Phase 2 或其他项目资源。若新实例 readiness 失败，不将流量切入该实例。

## 本地与公司依赖预检证据（2026-08-20）

- 本地 PaaS launcher 已以 `paas_mysql_dify` 启动 API/Dispatcher 与
  `feishu_worker_mysql_runtime` worker；`/actuator/health` 与 readiness 均为 `UP`。
  人为终止 worker 后，launcher 会 fail closed 停止整组进程；重新启动后 readiness 恢复。
- 应用连接公司测试库的只读断言为 `READ-COMMITTED`、session `+00:00`，正式 revision 为
  `0029_feishu_conv_time`。共享库只读基线为 24 个正式 runtime 对象、5 个旧 Phase 2 表、
  0 trigger；旧 Phase 2 revision 仍为 `0001_company_phase2_minimal`。
- 回归证据：MySQL Runtime `40 passed`；PG/MySQL contracts `8 passed`；PostgreSQL 正式
  Repository `83 passed`；PaaS/Runtime/Dify/Feishu 相关回归 `216 passed`。变更文件 Ruff
  format、`ruff check .`、`mypy src`、`git diff --check` 与无 Secret dist build 均通过。
- 公司 DevOps 的 Python 服务创建入口只接受 Git 仓库；当前登录用户没有已配置的 Git
  credential，仓库选择结果为空。当前 PaaS-ready 代码尚未提交到远程，且任务明确禁止 push，
  因此公司构建系统无法取得本次代码。未创建服务、流水线、Secret 或发布任务，也未修改任何
  其他项目资源。继续发布需要明确授权一个隔离远程分支，并由平台提供当前用户/项目专属的
  Git 只读凭证（或批准的等价源码制品入口）。

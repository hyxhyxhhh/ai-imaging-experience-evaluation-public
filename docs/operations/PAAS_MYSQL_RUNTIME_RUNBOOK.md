# 公司 PaaS MySQL Formal Runtime Runbook

## 部署对象

仅部署本项目非生产服务。容器入口为 `python main.py`，监听 `8080`，由 launcher 监督：

- `uvicorn apps.api.paas_main:app`：Formal API 与 MySQL-backed Dispatcher；
- `python scripts/run_feishu_worker.py`：飞书长连接、projector 与 delivery dispatcher。

任一子进程退出会使容器退出；K8s 负责按已批准策略重启。不要额外启动第二套 Feishu worker。

## Health

- `/actuator/health/liveness`：进程级 liveness；
- `/actuator/health/readiness`：同时检查 launcher/API/worker、公司 MySQL connectivity、
  `imaging_ai_runtime_alembic_version=0029_feishu_conv_time`、principal 与真实 Dify；
- `/actuator/health`：与 readiness 相同。

readiness 非 200 时不得接入流量。它不会执行 migration，也不会回退 PostgreSQL。

## 构建

Jenkins 通用构建节点不保证预装 Python；流水线使用只依赖 Git/POSIX 工具的 builder：

```sh
sh scripts/build_paas_dist.sh dist.tar.gz
```

本地镜像验证仍可使用 Python builder：

```powershell
uv run python scripts/build_paas_dist.py --output dist/paas
docker build -t imaging-ai-formal-runtime:local dist/paas
```

两个 dist builder 都只打包 allowlist 源码、Dockerfile 与无值模板；不会复制 `.env*`、Secret、测试、
受控 Excel 或数据库。镜像使用 Python 3.12、非 root UID/GID 10001。

## 配置

以 `.env.paas.example` 为变量名清单，在 PaaS Secret/config 管理中注入实际值。不得把 Secret
写入 Git、镜像、启动参数或日志。关键门禁：

- `PAAS_RUNTIME_ENABLED=true`；
- 端口必须为 8080..8089；
- 公司 MySQL 必须同时提供精确 target 与 `MYSQL_COMPANY_TEST_APPROVED=YES`；
- API profile 由 launcher 固定为 `paas_mysql_dify`，worker profile 固定为
  `feishu_worker_mysql_runtime`；不存在 PostgreSQL profile fallback；
- `FEISHU_WORKER_ENABLED`、`FEISHU_OUTBOUND_ENABLED` 必须显式为 true。

## 发布前后核对

1. 只读确认公司 Runtime revision 为 `0029_feishu_conv_time`；不执行 Alembic。
2. 记录旧 Phase 2 version/table counts 与共享库项目外 metadata 基线。
3. 发布本项目测试服务，确认三个 actuator endpoint。
4. 完成单聊与群聊各一条真实 E2E，并从正式 `imaging_ai_*` facts 追溯。
5. 再次只读核对 Phase 2 与非项目对象没有变化；确认无 trigger/procedure 调用。

## SIGTERM 与回滚

launcher 收到 SIGTERM 后先将 supervisor 标记为 stopping，再终止 worker 和 API，并在
`PAAS_SHUTDOWN_GRACE_SECONDS` 内等待；超时才强制退出。未提交事务由 MySQL 回滚，已提交
job/outbox/delivery 通过 lease/fencing 在重启后继续。

部署失败时只回滚或停止本项目 PaaS 测试服务，不修改数据库 revision、不删除正式事实，也不
触碰旧 Phase 2 或其他项目资源。

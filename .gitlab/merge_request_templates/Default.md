## 关联任务

- TASK：
- 目标 / 用户价值：
- 明确非范围：

## 变更摘要

-

## 事实源与边界

- [ ] 已读取 `AGENTS.md`、MASTER PLAN、DECISION LOG、相关 ADR 与任务契约
- [ ] 未自行改变评分公式、权重、阈值、知识权限或报告发布边界
- [ ] 未提交 `.env`、密钥、受控原文、本机绝对路径、运行产物或模型思维过程
- [ ] migration、Schema、OpenAPI、前后端契约已按影响同步

## 验证证据

```text
uv sync --frozen
uv run ruff check .
uv run pytest
uv run mypy apps src tests scripts
pnpm --dir apps/web install --frozen-lockfile
pnpm --dir apps/web contracts:check
pnpm --dir apps/web lint
pnpm --dir apps/web test
pnpm --dir apps/web build
```

- 实际退出码 / 数量：
- PostgreSQL / 浏览器 / 外部服务验证：
- 未执行项与原因：

## Review

- Review 范围：`<base>..<head>`
- [ ] 实施者已完成完整 diff 自查
- [ ] 独立 Codex Review 已完成
- [ ] P0/P1 已清零；P2 已修复或登记后续任务
- 回滚方式：

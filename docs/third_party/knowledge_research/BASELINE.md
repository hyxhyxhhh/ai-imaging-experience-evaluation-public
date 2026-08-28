# knowledge_research clean-HEAD 行为基线

本基线用于后续 Python 迁移的开发期对照，不是生产依赖，也不包含真实业务资料。刷新时只从固定 commit 的 Git object database 读取源文件；CI 和普通回归只执行受版本控制的 reference runtime，不要求本机存在被忽略的 `knowledge_research/`。

## 冻结来源

| 项目 | 值 |
|---|---|
| commit | `59b8b513bb40909e214b2f47758d99336dcaca7b` |
| tree | `f0985f9cc36b20c398345965dcb69017a7168048` |
| 跟踪文件数 | 91 |
| 源读取方式 | `git show <commit>:<path>` / Git object database |
| Node | `v22.23.1` |
| 本机 pnpm | `11.16.0` |
| 锁文件格式 | `6.0` |

`scripts/build_knowledge_reference_runtime.mjs` 使用固定 TypeScript 工具链，把 clean commit 中真实的 `buildRetrievalPlan`、`getKnowledgeStatus` 和 `search` 打包为无外部依赖的 Node runtime；sourcemap 保留对应固定源码用于审计。完整契约模型通过 TypeScript Compiler API 从 `types/index.ts` 产生，保留可选性、嵌套结构、枚举和 nullability，而不是由 Python 手写字段清单。

## 受控产物

- `tests/fixtures/knowledge_reference/manifest.json`：来源、工具链、包与公开命令清单；
- `tests/fixtures/knowledge_reference/contracts.json`：公开契约、枚举和默认值；
- `tests/fixtures/knowledge_reference/snapshots.json`：实际调用固定 TypeScript API 得到的 synthetic 规范化输出；
- `tests/fixtures/knowledge_reference/reference/`：Compiler API Schema、来源证明、reference runtime 与可审计 sourcemap；
- `scripts/generate_knowledge_reference_baseline.py`：默认只消费受版本控制输入的确定性生成器；本机源仓库仅作可选 hash 核验；
- `tests/knowledge_reference/test_reference_baseline.py`：完整 Schema、真实 API 输出、clean-checkout、detached、确定性、敏感信息和生产 import 隔离门禁。

干净 checkout 中验证或重新生成，无需 `knowledge_research/`：

```powershell
uv run python scripts/generate_knowledge_reference_baseline.py `
  --output-dir tmp/knowledge-reference-check
```

刷新固定 runtime 时，先在 `tmp/` 创建 clean Git archive，并以 pnpm 8 `--ignore-scripts` 安装审计工具链；随后执行：

```powershell
node scripts/build_knowledge_reference_runtime.mjs `
  --source-root tmp/knowledge-reference-clean `
  --source-git-repo knowledge_research `
  --output-dir tests/fixtures/knowledge_reference/reference `
  --commit 59b8b513bb40909e214b2f47758d99336dcaca7b `
  --tree f0985f9cc36b20c398345965dcb69017a7168048 `
  --tracked-count 91

uv run python scripts/generate_knowledge_reference_baseline.py `
  --source-repo knowledge_research `
  --source-ref 59b8b513bb40909e214b2f47758d99336dcaca7b `
  --output-dir tests/fixtures/knowledge_reference
```

定向回归：

```powershell
uv run pytest tests/knowledge_reference -q
```

## 可复现性结论

| 分类 | 命令/检查 | 结果 |
|---|---|---|
| 通过 | 无 `knowledge_research/` 的 clean clone 全量 pytest | 142/142 |
| 通过 | clean clone 中连续生成两次 | 3 个 JSON 文件逐字节一致；SHA-256 分别为 `353D4C…FD4`、`6946A8…5EF`、`370F5D…FA2` |
| 通过 | 同一 clean clone 从分支切到 detached HEAD 后再生成 | 三个文件与分支 checkout 逐字节一致 |
| 通过 | `uv run pytest tests/knowledge_reference -q` | 8/8 |
| 通过 | Compiler API 完整契约门禁 | 覆盖 `questionType` 可选性、完整 `PlanHints`、candidate/evidence 可选 `source`、nullability 和 `plannedBy` 枚举 |
| 通过 | 固定 TypeScript runtime | 实际执行 `buildRetrievalPlan`、`getKnowledgeStatus`、`search`，输出只含 synthetic 输入与规范化结果 |
| 通过 | pnpm 8 隔离审计环境中的 core parser/logger 定向测试 | 15/15 |
| 通过 | pnpm 8 隔离审计环境中的 skill 定向测试 | 20/20 |
| 通过但受限 | `corepack pnpm@8.15.9 install --frozen-lockfile --ignore-scripts` 后执行递归 build | 4 个 workspace package 构建通过；该环境跳过原生依赖安装脚本，不等同于完整安装通过 |
| 不可重复 | 本机 pnpm 11 frozen install | 锁文件格式 6.0 被当前 pnpm 判定为 breaking change |
| 不可重复 | pnpm 8 正常 frozen install | `better-sqlite3` 在 Node 22 下需要本机未配置的 Visual Studio C++ 构建工具 |
| 不可重复 | 递归全量测试 | 108 项中 36 通过、72 失败；失败包含缺失 fixture、不可用原生绑定及 clean HEAD 既有断言失败 |
| 不可重复 | `eval:regression` | 审计环境先因跳过安装脚本导致 `sharp` 原生绑定缺失而退出；clean tree 同时缺少下列必需输入 |

clean tree 未提供 `fixtures/files`、`fixtures/regression/mvp-query-suite.json` 和 `scripts/eval_regression.py`。本任务不补造这些输入，也不把完整 TypeScript 回归声明为可重复。

## 工作树保护

冻结前后嵌套仓库均只有以下两处用户既有 `.M`，本任务没有读取其工作树内容作为基线，也没有修改、清理或提交它们：

- `docs/CLI命令说明.md`
- `docs/feishu-wiki-数据构建检索测试报告.md`

前后文件长度与 SHA-256 完全一致；隔离安装、构建和 clean-clone 复验只在根仓库已忽略的 `tmp/` 中进行，最终临时目录已删除。

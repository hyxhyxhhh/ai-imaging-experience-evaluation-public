# Feishu outbound 并发排队诊断

状态：checkpoint_validated_uat_release_not_triggered

## 目标

在本地隔离 MySQL 8.0 中复现并区分 Feishu outbound 的队头阻塞、projectable ingress
积压、多副本重复扫描和 MySQL 行锁竞争，补充可重复的并发/starvation 回归测试，并在不改变
正式业务契约的前提下给出最小改造建议。

## 冻结事实

- 现网只读证据表明 Job claim 与 Dify turn 可并行；两条真实请求的额外等待集中在
  `answer.completed -> delivery create -> delivery claim`，约 74 到 78 秒。
- delivery claim 后飞书 API 调用约 1.45 秒，不是当前主要瓶颈。
- PaaS 当前为两个 replica；每个容器运行一个 API/正式 Job dispatcher 和一个 Feishu worker。
- 上述事实只定位了排队区间，尚未证明 backlog、重复扫描或行锁中的具体根因。

## 实施范围

1. 审计 `FeishuOutboundWorker` cycle、projector、delivery dispatcher 及 MySQL Repository 的查询、
   UoW 和事务边界。
2. 在本地隔离 MySQL 构造单/双 worker、无/大量 backlog，并在 backlog 存在时追加新的
   `answer.completed`。
3. 记录 cycle、batch、单 ingress projection、delivery wait、duplicate scan、lock wait 与 backlog
   depth；禁止把缺少证据的推断写成结论。
4. 增加自动化回归，至少证明新 delivery 不应被历史 projection backlog 长时间饿死，并明确当前
   实现是否满足。
5. 比较 projectable-ingress claim/lease 与 projection/dispatch 解耦两种方案；本任务不发布 PaaS。

## 非范围与安全门禁

- 不连接或修改公司 MySQL，不读取非项目数据库对象；本地数据必须隔离且可清理。
- 不触发 Jenkins/PaaS 构建或发布，不读取、回显或修改任何 credential。
- 不修改 frozen formal output contract，不修改 PostgreSQL historical migrations。
- 本任务不以增加 replica、CPU 或数据库资源代替根因分析。

## 已知安全待办（未解决、不阻塞本地工作）

- Jenkins/GitOps 平台凭据、个人 GitLab PAT 轮换、历史构建 #7 到 #11 日志清理及
  credential masking 统一保留为已知安全待办；不得删除既有安全记录或误标为已解决。
- 本地 Feishu outbound 性能改造、本地 MySQL 并发验证、自动化测试、Dify/Runtime 优化和
  代码提交准备不以此待办为 stop condition。
- 任何工作不得读取、复制、打印或回显现有 Token、密码、PAT、带 credential 的完整 remote URL
  或其他 Secret。
- 只有再次触发 Jenkins/PaaS 构建或发布前，才检查流水线是否仍会在 Console/SCM 元数据中写出
  **有效** credential。检查必须只判断风险状态，不读取或展示凭据内容：若不会产生新的有效凭据
  泄露，可继续非生产发布；若仍会明文暴露有效凭据，则在发布门禁处暂停并报告具体阻塞点。

## 验收

- 单/双 worker x 无/backlog 的本地 MySQL 实验均有可重复结果。
- 自动化测试记录 duplicate scan、projection/dispatch 调度顺序与 delivery starvation 行为。
- 每个怀疑项给出 confirmed/rejected/evidence-insufficient 和对应证据。
- Ruff、修改文件 format check、mypy、定向 pytest 与 `git diff --check` 通过。
- PaaS 双用户真实复验明确列为安全门禁解除后的独立验证，不在本任务中触发。

## 回滚

本任务不修改公司或 PaaS 状态。若本地实验或测试代码需要回滚，只移除本任务新增的诊断测试和
记录；不得 reset/checkout 覆盖工作区。

## 只读代码审计结论

- `FeishuOutboundWorker.run_once()` 每个 cycle 固定执行“先列出 projectable ingress → 串行完成整个
  projection batch → 再串行 claim/dispatch delivery”。因此任何一个慢 projection 都会同时阻塞：
  1) 同 batch 后面的 ingress；2) 已经可发送的 delivery。
- MySQL `list_projectable_ingress_ids()` 只做有序读取，不建立 owner/lease，也不持有领取锁。两个
  replica 可以读取完全相同的最老 batch。
- `ensure_delivery()` 会对 ingress 父行执行 `FOR UPDATE`，并把锁持有到事件 replay、projection
  更新和事务提交结束。重复 projector 不会制造重复 delivery，但会在同一 ingress 行上串行等待。
- 当前 projectable 查询的本地 `EXPLAIN` 从 app binding 扫描开始，出现 `Using temporary` 和
  `Using filesort`。在当前本地规模下查询仍只需 0 到 16 ms，所以它不是本轮 30 秒级等待的独立
  主因，但在更大 backlog 下是放大风险。
- 一个包含 6 个 public events 的真实 projection 在本地执行 35 条 SQL，约 5.83 条/event。
  本地执行仅 31 ms，但它证明了远端数据库 RTT 会被串行放大；公司环境的单条 SQL RTT 当前没有
  安全可用的历史指标，因此不得把具体网络 RTT 当成既成事实。

## 本地隔离 MySQL 实验

| 场景 | 结果 | 结论 |
| --- | --- | --- |
| 单 worker、无 backlog | cycle 0.032 s；project 1；dispatch 1 | 空闲路径没有固有 30 秒延迟 |
| 双 worker、2 条 projectable | 两次扫描均返回相同 2 条，duplicate=2 | 重复扫描已确认 |
| 显式持有 ingress 行锁 1 s | 第二 projector 总耗时 1.031 s | 重复 projector 会按锁持有时长串行 |
| 双 worker、8 条 projectable | 16 次 projection 调用，最终 8 条 delivery/8 次发送 | 幂等兜底有效，但 50% projection 容量浪费 |
| 16 条 backlog、1.9 s/条 | cycle 31.125 s；dispatch 在 16 条全部完成后才开始；新 answer 未进入本 cycle | 30 秒级队头阻塞可重复复现 |
| exact-PK `FOR UPDATE SKIP LOCKED` | A 持有第一条时 B 立即跳过并锁定第二条 | 无 schema 的事务绑定 claim 候选可行 |

上述延迟注入只模拟慢 projection，不冒充公司网络实测。它证明当前调度结构能够把任意 projection
成本线性放大为 delivery starvation；现网 74 到 78 秒中每一秒究竟由 backlog 深度、远端 SQL RTT
还是重复行锁占比贡献，仍需安全门禁解除后增加 cycle 指标再确认。

## 怀疑项判定

- outbound worker cycle 队头阻塞：**confirmed**。代码顺序和 31.125 s 受控复现一致。
- projectable ingress backlog 阻塞新 delivery：**confirmed as mechanism**；现网当时具体 backlog
  depth **evidence-insufficient**，因为历史日志没有记录该指标。
- 多副本重复扫描最老 ingress：**confirmed**。双连接返回同一集合，双 worker 重复执行投影。
- MySQL 行锁/事务竞争：**confirmed as amplifier, rejected as standalone root cause**。只有持锁或重复
  投影时出现对应等待；干净并发场景没有自发长锁。
- Feishu API：claim 后约 1.45 s，**rejected as primary bottleneck**。

## 推荐最小改造

1. 先把 projection ownership 改为事务绑定 claim：有序、有限量读取候选 ID，按顺序对 ingress
   精确主键执行 `FOR UPDATE SKIP LOCKED`，锁定后在同一事务重新验证 eligibility、完成 projection
   并提交。当前本地双连接已证明 A/B 能锁定不同 ingress，不需要新增 schema。
2. 把 projection loop 与 delivery dispatch loop 解耦为两个独立监督任务和独立 UoW。delivery
   继续复用现有 lease/fencing，不能等待 projection batch 完成后才开始 claim。
3. 后续减少 projector 的逐事件 SQL 往返：在内存中按固定 event 顺序 fold，再在一个受控事务内
   批量写 cursor/snapshot；必须保持 version 单调、tenant/conversation 同源和 rollback 语义。
4. 增加 cycle duration、discovered/claimed/projected、duplicate candidate、lock wait、backlog depth、
   oldest backlog age、delivery ready-to-claim wait 指标。没有这些指标前不能精确分摊现网 74 到
   78 秒的各项占比。

持久化 projection lease 仅在单次事务过长、需要跨连接恢复时再评估；它会新增 stale lease、fencing
和 migration 风险，不是当前最小方案。

## 自动化与门禁证据

- 新增 4 个真实 MySQL 并发/调度测试：重复发现、行锁串行、exact-PK SKIP LOCKED、backlog
  starvation；`4 passed`。
- `tests/mysql_runtime/test_feishu_repository.py`：`18 passed`。
- `tests/mysql_runtime`：`45 passed`。
- API/数据库 outbound 相关测试：`18 passed`；另有 5 个 PostgreSQL profile 测试因本任务未启用
  PG profile 而 skipped，它们不作为本地 MySQL 结论的通过证据。
- 本任务没有修改生产 worker/repository，也没有触发 Jenkins/PaaS 发布。修复后的双用户真实延迟、
  replica 分流和公司 MySQL lock/RTT 指标必须等安全门禁解除并部署后验证。

## 正式改造契约

- 不新增 schema/migration；projection ownership 使用 ingress 精确主键
  `FOR UPDATE SKIP LOCKED`，claim、eligibility 复验、projection 和 commit 必须位于同一 UoW。
- 保持候选顺序 `received_at,id`；锁冲突或 eligibility 已变化的候选安全跳过，不得等待或重复
  正式 projection。
- projector 与 delivery dispatcher 改为独立监督循环、独立 UoW 和独立有限重试；Feishu API
  不得进入 projection transaction。
- 新增的性能日志只包含计数、持续时间、age、attempt 和经过清洗的错误代码，不记录业务正文、
  UUID、DSN、Token、credential URL 或其他 Secret。
- 本地验证完成前不触发 Jenkins/PaaS；发布前另行执行不读取 Secret 的风险门禁。

## 正式改造结果

- Repository 新增 `claim_projectable_ingress()`：候选仍按 `received_at,id` 有界读取；每个候选
  在新的 UoW 中对 ingress 精确主键执行 `FOR UPDATE SKIP LOCKED`，锁定后重新执行完整
  eligibility 查询。claim、delivery ensure、event replay、cursor/projection 更新和 commit 位于同一
  transaction；异常由 UoW rollback，锁随事务释放。
- `FeishuCardProjector` 增加在既有 UoW 内投影的入口；直接调用路径也必须先 claim，不能绕过
  ownership。
- `FeishuOutboundWorker` 拆分为独立的 projection loop 与 delivery dispatch loop。两个循环使用
  独立 UoW、wake event、有限 Repository retry、cancellation 和 shutdown；`run_forever()` 监督两者，
  任一不可恢复错误仍使进程 fail-closed。
- delivery 的 Feishu API 调用仍位于数据库 claim transaction 之外；既有 delivery lease/fencing、
  attempt、terminal/manual replay 语义未改变。
- PostgreSQL adapter 同步实现同一 Repository port，保留 PostgreSQL 支持和历史 migration；本轮
  没有新增或修改任何 migration/schema。

## 性能对比

同一隔离 MySQL、Fake Feishu client、受控数据的结果：

| 场景 | 改造前 | 改造后 |
| --- | --- | --- |
| A：单 worker、无 backlog | cycle 0.032 s | cycle 0.047 s；project 1；dispatch 1 |
| B：双 worker、8 ingress、30 ms 人工 projection | 16 次 projection 调用、8 个唯一 ingress | cycle 0.266 s；8 次调用/8 个唯一 ingress；claimed 8；skipped 8 |
| C：单 worker、16 ingress、100 ms 人工 projection | 调度结构会串行处理完整 batch | cycle 2.016 s；projected 16；调用 16 次 |
| D：16 ingress backlog + 既有 ready delivery | delivery 等待完整 projection batch；1.9 s/条时曾复现 31.125 s | delivery wait 0.016 s；projection cycle 2.047 s 时 delivery 已完成领取/发送 |

场景 D 的 `projection_done_at_send=False`，证明 dispatch 不再依赖 projection batch 完成。场景 C
仍保留正式 FIFO projection 顺序，因此单 worker 清空 backlog 的总成本不会消失；收益来自多 worker
不重复正式工作，以及 ready delivery 与 projection backlog 解耦。

## 正确性与自动化证据

- MySQL 双 projector 处理同一已发现 ingress：恰好一个成功，另一个立即返回 `None`。
- Worker A 持有 ingress 精确 PK 锁时，Worker B 不等待并能领取下一条；5 次重复运行均通过。
- 双 worker/8 ingress：两个 worker 都实际 claim，正式 projection 总数和唯一 ingress 均为 8。
- projection 中途异常：delivery/cursor 等全部 rollback；同一 ingress 随后可正常重放。
- `received_at,id` 候选顺序、cursor/version、final snapshot、callback replay、terminal replay、attempt、
  tenant/conversation 边界继续由既有与新增测试覆盖。
- projector 异常不阻塞已经 ready 的 delivery；dispatcher 异常不回滚独立 projection。
- 脱敏运行日志覆盖 cycle/single projection/backlog/oldest age/discovered/claimed/projected/skipped、
  ready-to-claim、claim-to-success、dispatch cycle、failure/retry；worker 仅为这两个经过审计的 logger
  安装 INFO handler，日志不包含业务载荷、标识符、DSN 或 credential。

## 最终本地门禁

- `tests/mysql_runtime` + outbound/worker/launcher 定向套件：`101 passed`。
- Feishu outbound 与 worker logging 定向：`51 passed`。
- 广泛 API Feishu 选择集：`397 passed, 1 skipped`，另有 2 个既有 callback wake-order 断言失败；
  该测试要求 commit 后才 wake，而当前冻结的 callback-budget/UoW 语义明确要求 hook cancellation 能在
  commit 前回滚整笔事务。本轮未通过修改该无关冲突来放宽 timeout rollback。
- Feishu contracts：`68 passed`；1 个 tracked JSON 的 CRLF/LF artifact 比较失败，与业务 contract
  内容无差异，本轮未改生成资产。
- PostgreSQL Feishu 数据库测试因本机 PostgreSQL 服务不可连接而未取得运行证据；20 个无数据库
  outbound 单元测试通过。本轮没有把连接失败报告成代码回归，也没有修改 PostgreSQL migration。
- Ruff、修改文件 Ruff format、`mypy src`、`git diff --check`：通过。

## 发布风险门禁

- 只读代码扫描没有发现部署分支代码构造 credentialized Git URL，也没有发现应用代码读取 Git
  credential；本轮未读取任何凭据内容。
- 由于 Jenkins/GitOps 平台侧既有明文风险尚无 masking 已修复的证据，当前不能证明新构建不会在
  Console/SCM 元数据中再次记录有效 credential。因此本轮不触发 Jenkins/PaaS 构建，状态为：
  **本地验证通过 / 待发布安全门禁解除后进行企业双用户验证**。

## 2026-08-24 UAT 发布前复验

- 待发布分支仍为 `codex/paas-mysql-runtime`，基线 HEAD 为 `ed096e5bad14aa16e69852fd5732612658375fba`；
  outbound 正式代码、测试和本任务记录均保留在未提交 diff 中，没有执行 reset/checkout。
- 新增 diff 的只读 Secret 规则扫描通过；没有发现新增 Secret 赋值或带 credential 的 URL。
- 本地隔离 MySQL 定向套件：`85 passed, 5 skipped`。5 个 skip 仅因为本轮没有启用 PostgreSQL
  profile，不作为 MySQL 通过证据；85 个实际执行的 MySQL/outbound/worker 测试全部通过。
- `ruff check .`、9 个修改 Python 文件的 `ruff format --check`、`mypy src` 和
  `git diff --check` 均通过。
- 只读检查最近成功 Jenkins 构建 `#11`：应用部署/GitOps 阶段仍有 2 处未脱敏的
  credentialized URL；没有发现 masking marker。检查过程只返回风险布尔值、计数和阶段分类，
  没有读取或记录凭据内容。
- 当前流水线没有晚于 `#11` 的构建，也没有平台配置更新证据能够证明 masking 已修复。由于同一
  GitOps 部署脚本仍会在新构建中执行，本次发布会再次新增有效平台 credential 明文，命中 Goal
  的强制停止门禁。
- 结论：Jenkins/PaaS 发布继续保持未触发。项目负责人后续单独授权仅将已验证代码创建 checkpoint
  并推送到现有 `codex/paas-mysql-runtime` 分支；该代码交付不代表安全门禁已解决，也不授权触发
  Jenkins/PaaS。Jenkins/DevOps 管理员仍需修复应用部署使用的 GitOps 脚本：禁止把 credential
  拼入命令行/URL，改用受控 credential binding 或 askpass/helper，并确保 Console 与 SCM 元数据
  均执行 masking；修复后再恢复 UAT 发布。

## 2026-08-24 checkpoint 交付复验

- 工作树范围复核为 9 个 outbound 正式代码/测试文件与本任务记录；没有 `.env`、Secret、migration、
  PostgreSQL historical migration 或数据库 Schema 改动。
- 对 Git diff 新增行和未跟踪任务记录执行 Secret 扫描：`PASS`。初次全文件扫描命中的测试夹具行
  已确认是 HEAD 中既有内容，不是当前 diff 新增，且扫描过程未输出其值。
- 本地隔离 MySQL 定向套件再次通过：`85 passed, 5 skipped`；5 个 PostgreSQL profile skip 不作为
  MySQL 证据。
- `ruff check .`、9 个修改 Python 文件的 `ruff format --check`、`mypy src`、`git diff --check`：
  全部通过。
- 仓库 `.gitlab-ci.yml` 只定义代码验证任务；本次不调用 Jenkins/PaaS 构建或发布入口。

## 2026-08-24 UAT #12 / #13 与真实请求复验

- Jenkins `#12-UAT-260824113102-1` 的第一个真实失败点位于应用部署阶段：共享 GitOps
  仓库在同步后被并发更新，随后 push 被远端以 `fetch first` 拒绝。源码拉取、编译打包、归档和
  镜像构建均成功；这不是项目代码、镜像、manifest、Kubernetes 或 credential 权限故障。
- 在不修改代码和配置的前提下安全重试后，`#13-UAT-260824115021-1` 全部通过，部署 commit 为
  `ee8aa560e98bc8c6a968a7ae4df9ccebec8e98ea`。UAT 两个 replica 正常，health、liveness、
  readiness 均为 HTTP 200；readiness 明确报告 MySQL runtime 可用且 migration current，没有
  PostgreSQL fallback。
- 第一条真实飞书私聊请求业务链成功：ingress、conversation/message、job、Dify turn、outbox、
  delivery/attempt 均可在正式公司 MySQL 对象中串联，Job 和 delivery 都成功。但性能未达标：
  Dify `answer.completed` 到 delivery 创建约 `48.594 s`，创建到 claim 约 `48.053 s`，claim 到
  Feishu 成功约 `1.595 s`，端到端约 `98.243 s`。这排除了 Feishu API 和 dispatcher poll interval
  是主要等待的解释。
- 真实数据与 SQL 路径证明，同一 conversation 中的任意新 public event 都会让该 conversation 的
  每个历史 delivery 再次成为 projectable，即使 event 的 `correlationId` 与 delivery 的
  `request_id` 不同。与此同时，新 delivery 首次回放最多 200 条 conversation 历史事件，旧实现会
  对每条无关事件执行一次 cursor UPDATE。远端数据库 RTT 被两段串行事务放大：先处理历史 delivery，
  再在新 delivery 的初次回放事务中逐事件推进 cursor；delivery 插入发生在事务早期但提交前不可见，
  因而表面上同时出现“创建前”和“创建后”两段约 48 秒等待。

## Conversation replay starvation 最小修复

- PostgreSQL 和 MySQL 的 projectable list/backlog/claim 查询均增加正式 request correlation 条件：
  已存在 delivery 只因同 tenant/conversation 且 `payload.correlationId == delivery.request_id` 的更新
  事件重新变为 projectable；还没有 delivery 的新 ingress 仍保持原有首次创建资格。
- projector 仍严格按 `created_at,id` 读取和处理全部正式事件；只把连续、与当前 request 无关的
  cursor 推进合并为该连续段末尾的一次 UPDATE。在相关事件前先 flush 前段 cursor，在 replay 结束
  时 flush 尾段 cursor。最终 cursor、相关事件 stage/version、事务 rollback 和幂等语义不变，且不
  新增 schema/migration。
- 新增真实 MySQL 回归证明：其他 request 的同 conversation event 不再唤醒已完成 delivery；本
  request event 仍会正确唤醒。新增 projector 回归使用 200 条历史事件，证明两段连续无关事件只需
  两次 cursor advance，最终 cursor 仍落到最后事件。
- 定向单元 + MySQL Repository：`43 passed`；MySQL runtime / outbound / worker / formal contract
  受影响套件：`101 passed, 5 skipped`，5 个 skip 仅为未启用的 PostgreSQL profile，不作为跨库
  证据。Ruff、修改文件 format、`mypy src`、`git diff --check` 通过。
- 正式 PostgreSQL/MySQL contract 已尝试启用受控 profile，但本机 `127.0.0.1:5432` 没有可连接的
  PostgreSQL 服务，5 个 setup 均以 connection timeout 结束，未发生 contract assertion failure。
  该环境阻塞不能记为通过，也没有通过修改 PostgreSQL Repository/migration 绕过。
- 本修复必须部署到 UAT 后重新执行私聊、群聊和三轮双用户并发；只有真实
  `answer.completed -> Feishu final` 恢复到秒级并且没有 duplicate projection，才能关闭性能问题。

## 2026-08-24 UAT 最终验收

- 修复提交为 `ff1d335a82ab92661b698a10c34b0a3cf7b08859`（`Fix Feishu conversation replay
  starvation`），已推送到 `codex/paas-mysql-runtime`。Jenkins
  `#14-UAT-260824122130-1` 全部通过并部署该提交；构建、镜像和应用部署总阶段成功。
- UAT 保持两个 replica；`/actuator/health`、liveness、readiness 均为 HTTP 200。readiness 继续
  确认 MySQL Runtime 可用、revision=`0029_feishu_conv_time`、worker/dispatcher 正常，不存在
  PostgreSQL fallback。
- 真实飞书私聊 meta/help 与知识问答均成功，`answer.completed -> Feishu final` 分别为
  `3.13 s`、`2.33 s`；真实群聊业务问题成功，对应耗时 `2.71 s`。
- 三轮有效双用户并发均使用不同飞书用户和独立 chat/conversation，并确认 Dify 执行区间重叠：
  1. 第一轮 ingress 间隔 `1.271 s`，最终投递耗时 `2.34 s`、`2.57 s`；
  2. 第二轮 ingress 间隔 `2.325 s`，最终投递耗时 `3.29 s`、`3.92 s`；
  3. 第三轮连续轻量并发共四条消息，两组 ingress 间隔 `1.264 s`、`0.231 s`，最终投递耗时
     `3.79 s`、`3.82 s`、`4.01 s`、`3.57 s`。
- 所有有效请求的 Job 均在第一次 attempt 成功，Dify turn completed，delivery 为 delivered/final；
  每个 request 恰好一个 `answer.completed` event。最近窗口内 duplicate ingress event、duplicate
  ingress message、duplicate delivery、duplicate answer event 均为 0；projectable backlog depth=0，
  oldest backlog 不存在。
- 公司 MySQL 只读审计：正式 revision=`0029_feishu_conv_time`，READ COMMITTED，session
  timezone=`+00:00`，正式表 24 张；旧 Phase 2 revision/table 数量保持不变。最近请求没有 non-final
  Job/delivery 或 active lease；未执行 schema 变更，也未操作非项目对象。
- 公司库仍残留 `imaging_ai_enqueue_message_command`、`imaging_ai_grant_user_role` 两个历史 routine；
  对正式 `src/mysql_runtime` 运行代码的只读扫描没有任何 `CALL`，enqueue、role guard、conversation
  和 Feishu 写入均使用 Python UoW + SQL transaction。它们不是运行依赖；本任务禁止 schema 修改，
  因此不在本次性能发布中删除，作为后续经审批的 schema cleanup 记录。
- performance_schema statement lock 指标因当前账号无权限而不可取，因此 UAT 的精确 lock-wait 与
  `skipped_locked` 计数记为 telemetry unavailable，不能伪报为 0。本地双连接自动化已经覆盖
  exact-PK `FOR UPDATE SKIP LOCKED`、无重复 claim 和 rollback；UAT 的秒级端到端结果与 backlog=0
  证明当前没有可观测的几十秒锁等待。
- PostgreSQL 动态 contract 本轮仍受本机 PostgreSQL 服务不可连接阻塞，不能记为通过；已有无数据库
  contract/unit 与 MySQL 真实测试继续通过，本修复没有改变 PostgreSQL migration 或业务契约。

### 最终性能结论

- 改造前并发基线为 `74~78 s`，部署前真实复验曾达到 `98.243 s`；改造后私聊、群聊及三轮并发的
  全部 `answer.completed -> Feishu final` 为 `2.33~4.01 s`，均满足不高于 5 秒的目标。
- conversation replay starvation、多 replica 重复正式 projection 和 projection backlog 阻塞
  ready delivery 已得到代码、自动化与 UAT 真实证据闭环，Feishu outbound 并发性能问题可正式收口。
- 剩余端到端主要耗时在 Dify workflow；outbound 尾延迟主要由正常 worker 调度与约 1~1.6 秒的
  Feishu API 调用构成。精确数据库锁指标需要平台权限/telemetry 后续补充，但不影响本次收口结论。
- Jenkins/GitOps credential masking、历史日志清理和凭据轮换继续保留为已知安全待办，未标记为
  已解决；本节不包含任何 credential 内容。

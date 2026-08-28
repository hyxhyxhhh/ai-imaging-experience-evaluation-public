# ADR-0010 企业飞书 MVP 通道边界

状态：accepted（用户已确认方案，不代表已实现）
日期：2026-08-11
关联任务：`TASK-011A`

## 决策

TASK-011A 采用企业自建飞书应用的长连接事件接收作为主通道，复用现有 formal Conversation/Command、PostgreSQL 事实库、Dify Chatflow 和公开进度事件。飞书适配器只负责通道协议、身份映射、消息幂等、公开状态投影和发送重试，不复制业务编排、评分或结果持久化。

```text
飞书事件 -> 官方 SDK 鉴权/加密与 message_id 幂等 -> 服务端身份映射
         -> formal Conversation + Command -> PostgreSQL / Dify 业务链
         -> 持久化公开事件 -> 飞书进度卡片与最终结果卡片
```

## 冻结边界

- 长连接是 MVP 主方案；普通 webhook 仅可作为明确批准的回退或测试适配器。
- 长连接必须使用飞书官方 SDK；连接鉴权与传输加密由 SDK 处理，不自行复制 webhook 的 Verification Token/Encrypt Key 验签解密流程。若未来批准 webhook 回退，再单独冻结该安全契约。
- App ID、App Secret、Dify Key 和数据库凭据只允许存在服务端受控配置。
- 客户端 payload 不得决定 `tenant_id`、用户权限、scope、classification、`resultRef` 或正式分数。
- 用户确认本阶段公开知识回答与 AG23 基础档位属于企业租户内部可见信息，允许同租户全员在单聊及内部群聊查看；该决定不授权受限原文、密钥、Prompt、Provider 原始响应、未批准评分或报告发布。
- 群聊只响应同租户内部群中用户明确 `@机器人` 的消息；外部群、跨租户事件、机器人发送的消息和普通未 @ 群消息必须拒绝或忽略。
- 同一飞书 `message_id` 必须幂等：重复投递不得创建重复 Command、业务结果或最终回复。
- `event_id` 用于传输投递去重，`message_id` 用于业务命令去重；正式 Idempotency-Key 必须由服务端稳定派生。
- 进度卡片只投影已持久化公开事件；最终结果卡片从 PostgreSQL 授权 snapshot 重建。
- 默认测试零飞书网络、零真实凭据；真实联调必须使用显式受控 profile，并可停用、轮换和回滚。
- 不新增评分公式、权重、阈值、准出线或报告发布权限；正式计算仍仅限已批准的 AG23 基础档位。
- 飞书没有 Web 页面隐含的 `activeRunRef`。AG23 查询必须由服务端在当前租户的授权运行记录中确定性解析并绑定唯一运行对象；零个或多个候选都进入澄清，模型生成或用户伪造的 UUID 不得直接驱动评分。
- 首次 app/identity/chat mapping 不得借生产 ingress 回调自举。onboarding 使用默认关闭的独立状态机，
  只在受控 discovery mode 内接收一条单聊 challenge 与一条内部群明确 `@机器人` challenge；两条事件
  必须 app 精确一致、同 tenant、同一 user sender、在同一短期窗口内且无冲突，才形成候选。该路径不写
  ingress、不提交 formal Command、不运行 Dify/评分，也不发送卡片。
- onboarding challenge 明文是短期本地操作凭证，只能写入根锚定、Git ignored 的
  `.task011a-local/` 私有目录；公开 evidence 只含固定状态、计数和 SHA-256。原始 App Secret、数据库
  配置和 tenant/open/chat/bot ID 不得进入公开 evidence、日志或 CLI。
- discovery 只产生外部身份候选，不能决定业务身份。后续数据库解析必须得到唯一 active tenant/user 与
  唯一有效 active S1 permission scope；零候选或多候选均 fail closed。缺少 S1 时不得创建、复制或回退
  到 S2，也不得比较业务 tenant key 与飞书 tenant key。

## 可靠性语义

- 长连接事件处理函数必须在飞书规定的 3 秒内完成持久化接收/幂等登记并正常返回；Dify、评分和消息发送在回调外异步执行。
- 长连接断开：指数退避重连；不得重复消费已确认事件。多个客户端按飞书集群随机投递语义共享 PostgreSQL 幂等事实，不假设广播。
- 乱序事件：按 PostgreSQL command/event 顺序投影；旧事件不得覆盖新状态。
- 发送失败或超时：有限重试，超过上限进入可审计失败状态，不循环刷屏。
- 撤回、不可见或权限不足：转为受控失败/澄清提示，不伪造成功结果。
- 回滚：停用飞书 profile 或入口后，Web/formal API、PostgreSQL、Dify 和离线路径保持可用。

## 非目标

本 ADR 不批准真实密钥进入仓库、生产公网暴露、独立飞书数据库、进程内状态作为事实源、完整评分或模型思维链展示。开发实现完成前不得操作飞书管理页；真实应用配置、权限申请、发布和 smoke 由后续显式受控步骤执行。

本 ADR 也不批准调用者为 onboarding 指定任意本地路径。生产路径固定为仓库根
`.env.task011a.local` 与 `.task011a-local/`；profile 更新必须执行 symlink/reparse/hardlink、Git ignore、
大小、UTF-8、dotenv grammar、重复 key、插值、CAS、独占锁、原子替换和 ACL 门禁。Windows 无法证明
ACL 仅允许当前用户、SYSTEM 与 Administrators 时必须 fail closed。

任何 session、challenge、evidence、profile temp/recovery 或空锁文件都必须通过 ACL-aware exclusive-create
端口创建：最终私有 ACL 必须在写入第一个 payload byte 前随句柄建立，禁止 write-then-chmod/DACL。Windows
缺少该原子 primitive 时在创建文件前 fail closed。prepare 另用固定 `onboarding-session.lock` 串行化；已有
正式文件或 recovery/temp 一律要求显式 recovery/reset，不得静默覆盖。session 仍最后替换为 commit marker，
任何中断后的消费者还必须校验 session 与公开 evidence 中的 session hash/完整 bundle 一致，不能只判断文件
存在。

第 7B-2 轮把 Windows port 冻结为公开 Win32 API 的 stdlib `ctypes` 实现：私有目录使用
`CreateDirectoryW`、私有文件与空锁使用 `CreateFileW(CREATE_NEW)`，创建时即附带仅当前用户、SYSTEM、
Builtin Administrators 完全控制的 protected DACL。现有 profile 只能由固定 `profile-harden` mode 在不读
内容的前提下先核验 owner/reparse/hardlink、设置并复检同一 DACL；此操作不代表历史暴露已被抹除。未知、
继承、deny、宽泛或非 full-control ACE，未 protected DACL，以及无法解析的 owner/rights 均 fail closed。每条
allow ACE（包括只授予 `WRITE_DAC/WRITE_OWNER/DELETE/execute` 而无 data read/write 的 ACE）都必须属于上述
三类主体且为 full-control；任何非零 inheritance/propagation/inherit-only flags 均拒绝。

session/profile 锁不是 PID/mtime 猜测：writer 从创建首字节前到事务结束始终持有 OS no-share handle/独占锁。
显式 recover 只有能非阻塞取得该文件的独占所有权时才可删除 stale empty/partial lock；活跃 writer、access
denied 与未知状态都保持 locked。Windows 禁止用 `os.kill(pid, 0)` 探活；并发 recover 或新 writer 抢占时仍以
OS 独占所有权和 `CREATE_NEW/O_EXCL` fail closed。recover 还覆盖 profile update journal，但任何 profile 内容
读取前必须先验证最终私有 DACL。

Discovery 运行时继续与生产 worker 隔离：默认关闭 launcher 清洗 ambient 配置，`discovery-prepare` 只调用
bot-info 并提交短期 challenge generation，`discovery-capture` 的父进程限时监督只注册 v2
`im.message.receive_v1` 的 SDK 子进程。事件经官方 marshaller 与严格 DTO 后才进入状态机；普通消息忽略，
匹配挑战的任何身份、tenant、会话、mention 或时间冲突进入终态。capture 复用同一私有 store 的锁、recovery、
ACL 与 session-last commit，不写 PostgreSQL ingress/Command，不出站。SDK 无公开初连信号，进程存活不得
作为连接证据，父进程只使用公开 terminate/kill 收尾。

完整且有效的 `PREPARED/CAPTURING` 以及 `CAPTURED/FINALIZED` generation 不可由 recover 覆盖；明确
`CONFLICT/EXPIRED` 或可信 UTC 已过 `expires_at` 的 `PREPARED/CAPTURING` 可由 operator 显式清理后重新
prepare。无消息直到 challenge 过期时，supervisor 必须持久化一致的 `EXPIRED` session/evidence，不能永久
留下 READY/PARTIAL；即使 capture 未启动或已停止，status 也必须用 store 的可信 UTC 在同一锁内提交该过期
终态，但不得回收 lock 或覆盖 CAPTURED/FINALIZED。只有 prepare/capture 内层装载精确 env-file；
harden/status/recover 不读取 App 凭证。

第 7B-3A 轮把“同租户全员可用”落实为显式、默认关闭的 PostgreSQL audience，而不是隐式放宽身份检查。
app binding 默认 `mapped_only`；只有显式 `tenant_s1_public` 才绑定同 tenant 的 public user/scope。显式
identity row 一旦存在即具有负向覆盖优先级：disabled、字段不一致或当前授权无效都拒绝，不能借 public
fallback 绕过。完全没有 identity row 时，只有 SDK 已认证事件的 header/sender tenant 精确匹配 active app、
sender 为 user，且群聊先通过 internal allowlist 与明确 bot mention，才解析 public principal。

显式与 public 两条路径统一从 PostgreSQL 重验 tenant/user/scope、scope 当前有效且恰为 S1、至少一条当前
有效 active UserRole 及其 active Role；实际 role codes 排序去重，禁止通道硬编码角色。飞书专用 resolution
记录 `explicit_identity` 或 `tenant_s1_public`，accepted ingress 同事务保存该 source；拒绝/忽略 source 必须
为空。该 public principal 只覆盖已批准 S1 公开知识与 AG23 基础档位，不授权受限原文、未批准评分或报告
发布，也不自动创建 User/UserRole/Role/scope/identity。disable app 或恢复 mapped-only audience 即关闭
fallback，保留已提交事实与审计；当前 provisioning 只提供精确 app disable，任何 audience 重配置都须
另行批准且不得通过 mismatch 自动改绑。

第 7B-3B 轮的 `onboarding-finalize` 继续是独立、默认关闭的本地运维边界。TASK-003 profile 的位置不能由
调用者指定：生产 resolver 只从当前 worktree 的 resolved Git common dir 推导 original checkout 根，并只
接受该根精确、Git ignored、普通非 reparse、单 hardlink 的 `.env.task003.local`。专用 reader 只允许把
`TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_URL/TEST_DATABASE_RUNTIME_ROLE` 映射为对应 `DB_*`；其它行
不得物化、传递或记录，整个 profile 不得成为 `uv --env-file` 或裸 Alembic 输入。两个 DSN 与 role 必须复用
TASK-011A 固定 loopback `imaging_business_test` 门禁。读取 TASK-003 前还必须先由已加固 TASK-011A profile
完成不访问 `DB_*` 的固定内层 gate probe；默认关闭、缺字段或 mode 漂移时不得读取 TASK-003。

内部身份只在只读事务中按 distinct tenant/user/S1 scope tuple 唯一解析，并再次调用 7B-3A 权威授权
evaluator；多个有效 role 属于同一 tuple，零或多个 tuple 均 fail closed。finalize 以 onboarding generation
锁串行化，先用既有 ACL/CAS/journal 原子替换 profile，再以 session-last 提交同一 generation 的 FINALIZED
事实。profile 已精确替换但 session 仍 CAPTURED 的同代 replay 可以补交；部分匹配、generation/hash 漂移
或 recovery 状态不得自动合并。成功只准备后续显式 `provision`，不自动修改数据库 mapping、启动 worker、
连接飞书或发送消息。

第 7B-4 轮只补 discovery 的脱敏拒绝原因，不改变任何准入条件。受控真实 capture 的两次新 challenge 都在
第一条匹配消息进入 conflict，公开 evidence 只有单次 conflict 与零 capture/replay，因此尚不能判断具体结构
门禁。为避免通过读取 raw payload、异常正文或私有 session 诊断，领域层新增固定
`FeishuOnboardingRejectionReason` allowlist；SDK callback 只做严格规范化、匹配 challenge 和构造脱敏 candidate，
sender/app/tenant/timestamp/mention/chat/cross-message/existing-kind 等原因均由领域状态机按固定顺序决定。

公开 onboarding evidence 的 `rejection_reason` 是 optional nullable 兼容字段：新 conflict 写一个固定 enum，
其它状态必须为空；旧 v1 conflict evidence 没有该字段仍可读取。普通不匹配文本继续 ignore，无法规范化或未知
异常固定 fail closed 为 `unknown_or_normalization`。reason 不进入 CLI，且不得含任何原始 ID、hash、路径、
正文、时间值、SDK payload 或异常文本；终态 conflict 后的并发晚到事件不得覆盖已提交 reason。该诊断只能用于
下一次受控 capture 定位，禁止据此放宽 same sender/tenant、明确 @、chat type、时间窗口或其它安全门禁。

第 7B-5 轮在 7B-4 固定 reason 的受控复采中定位到首个拒绝原因为
`header_timestamp_after_callback_now`；同轮公开 HTTPS Date 探针只证明该次 `server_minus_local_seconds`
约为正 1.2 秒，不构成飞书平台永久时钟保证。为避免可信服务端时钟与传输抖动造成微小误判，领域层冻结
`DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE=5 seconds`，且不允许 payload、环境变量或 operator 调整：header/message
事件时间只允许落在 `[issued_at - 5s, callback_now + 5s]`。session 的 callback `now` 仍严格位于
`[issued_at, expires_at]`，TTL、finalize、provision 窗口均不延长；超出容差仍保留精确 before/after reason。
该容差的安全前提是 challenge 使用 CSPRNG 且 issued 前不可知；same app/tenant/sender、chat/@、message
fingerprint 与所有其它门禁完全不变。

## 验收门禁

实现必须先通过离线契约/集成测试和本地 PostgreSQL 验证，再申请显式企业飞书 smoke；未满足身份、幂等、审计、权限和回滚证据时不得进入领导演示。

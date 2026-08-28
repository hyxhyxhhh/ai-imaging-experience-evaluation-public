# 企业飞书独立 worker 运行与回滚手册

本手册冻结 TASK-011A 的运行与验证边界。官方 SDK 接线、受控 provisioning/live evidence 工具与默认离线
门禁均已实现；版本 1.0.0 已于 2026-08-11 确认发布，应用状态为“已启用”。2026-08-13 的受控真实验证已
完成单聊知识问答及内部群原生明确 @ 的 AG23 基础档位成功闭环；结束后 profile、入口、tunnel 与 runtime
均已回滚。所有 profile 仍属于不可触碰外部状态，不得打开、解析、回显或复制其凭据内容；平台发布和单次
受控成功也不授权长期启用临时入口或扩大 S1/评分边界。

## 线上发布状态（2026-08-11）

- 应用状态为“已启用”，页面提示“当前修改均已发布”；
- 版本 1.0.0 状态为“已发布”；
- 应用为企业自建应用，移动端和桌面端默认能力均为机器人；
- 订阅方式为长连接接收事件；
- 可用范围为所有员工；机器人不允许加入外部群，外部用户不允许与机器人单聊；
- 申请理由显示“暂无”，不得自行补造；
- 页面可见发布通过时间；本记录不抄录具体人员、应用 ID、URL、token、密钥或其它凭据；
- 平台发布状态不完成真实飞书 E2E，本次核验也未查看、读取、复制或记录任何 Secret。

应用发布后仍须使用本地受控 profile 完成真实单聊、内部群明确 `@机器人`、重复消息幂等、脱敏审计及
停用/恢复回滚门禁；不得以发布状态替代运行验证。

## 最小权限与事件

企业自建应用只申请并在受控环境核验以下最小能力：

- 单聊消息读取：`im:message.p2p_msg:readonly`；
- 群内明确 `@机器人` 消息读取：`im:message.group_at_msg:readonly`；
- 以应用身份回复及更新本应用消息：`im:message:send_as_bot`；
- 事件订阅仅注册 v2 `im.message.receive_v1`。

不得申请群聊全部消息权限，不注册 v1/customized/card-action 事件，不复制 webhook Verification Token/Encrypt Key 流程。版本 1.0.0 的可用范围与通道策略以上述发布证据为准；正式权限名称仍须在真实联调的受控 preflight 中复核，任何额外权限必须重新 Review。

## 配置与启动

默认 `APP_ENV=development`、`FEISHU_WORKER_ENABLED=false`。只有以下双门禁同时成立，进程才读取 App ID、App Secret 和数据库配置：

```dotenv
APP_ENV=feishu_worker
FEISHU_WORKER_ENABLED=true
FEISHU_OUTBOUND_ENABLED=true
FEISHU_APP_ID=
FEISHU_APP_SECRET=
FEISHU_WS_CONNECTION_COUNT=1
FEISHU_POLL_INTERVAL_SECONDS=0.5
FEISHU_BATCH_SIZE=20
FEISHU_WORKER_ID=feishu-worker
DB_URL=
DB_POOL_MAX=5
DB_STATEMENT_TIMEOUT_MS=5000
DB_SSL_MODE=require
```

值只能保存在 Git 忽略、访问受控的服务端 profile。先由独立迁移角色完成当前 Alembic migration，再启动单独进程：

```powershell
uv run --env-file <ignored-feishu-profile> python scripts/run_feishu_worker.py
```

## Provisioning 与 live evidence 专用入口

默认 worker 配置不足以授权 live 操作。专用入口额外要求：

```dotenv
APP_ENV=feishu_worker
FEISHU_LIVE_VERIFY_ENABLED=true
FEISHU_LIVE_PROFILE=.env.task011a.local
FEISHU_LIVE_MODE=
```

执行者只可在仓库根目录准备精确命名、已被 Git ignore 的 `.env.task011a.local`；不得把 profile 内容
粘贴到聊天、日志或任务文档。外部 `tenant_key`、用户 `open_id`、可选内部群 `chat_id` 与 bot
`open_id` 应由获批应用的受控事件/管理步骤取得后仅填入该 ignored profile，工具不猜测、不搜索其他
profile，也不申请通讯录或群全量消息权限。内部 tenant/user/permission scope UUID 必须由项目数据库的
受控运维步骤选择，三者必须已存在、active、属于同一 tenant，scope clearance 必须恰好为 S1。

### Onboarding 身份发现边界

用户最多只在本机填写 `FEISHU_APP_ID` 与 `FEISHU_APP_SECRET`，不得人工猜测或抄录外部
`tenant_key/user open_id/group chat_id/bot open_id`，也不得抄录内部 tenant/user/scope UUID。Round 7B
按以下独立模式补齐 bootstrap，且不复用生产 ingress/worker：

1. `profile-harden`：在首次读取 profile 前原子收紧并复检固定 DACL，再由 CAS 设置 onboarding gate/mode；
2. `discovery-prepare`：由 7B-2 在显式 gate 下使用官方 bot-info 取得 bot open ID，并生成两条不同的
   32..64 位小写十六进制 nonce；
3. `discovery-capture`：由 7B-2 的限时父进程监督官方 SDK 子进程，仅捕获一条单聊 challenge 和一条
   内部群明确 `@机器人` challenge；
4. `onboarding-finalize`：由 7B-3B 从固定 TASK-003 profile 只 allowlist 导入
   `TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_URL/TEST_DATABASE_RUNTIME_ROLE`，并从两个已验证 URL 派生同一个
   有效 `DB_SSL_MODE` 后写入对应 `DB_*` 字段，
   并从数据库唯一解析 active tenant、active user 与有效 active S1 permission scope；
5. 只有历史 FINALIZED generation 缺少上述 SSL 同步时，显式运行一次可重放的
   `onboarding-reconcile-db-ssl`；新 finalize 可直接跳过；
6. 上述步骤成功后才进入既有 `provision`、`preflight` 与 live evidence 流程。

Onboarding 还要求独立的 `FEISHU_ONBOARDING_ENABLED=true` 与精确 mode。该字段默认 false；若既有本地
profile 尚无此字段，只能由通过 ACL/CAS/锁门禁的 `profile-harden` 原子追加，不能要求用户再次
手工编辑或在聊天中提供值。

两条 discovery 事件必须 app 精确一致、header/sender tenant 一致、同一 user sender、消息类型正确、处于
同一 `30..900` 秒窗口；群消息必须只明确 mention 已获取的 bot。相同 event/message 指纹重推可幂等复用，
不同消息抢占同一 challenge、跨 sender/tenant、重复 nonce、过期或任何字段冲突均进入固定 fail-closed
状态。Discovery 不写 PostgreSQL ingress，不创建 Conversation/Command，不运行 Dify/评分，不发送卡片。

Round 7B-1 仅交付纯领域状态机和本地文件边界，不运行真实 prepare。固定本地文件为：

```text
.task011a-local/onboarding-session.private.json
.task011a-local/onboarding-challenges.txt
.task011a-local/onboarding-evidence.json
.task011a-local/onboarding-session.lock
.task011a-local/onboarding-session.recovery.json
.task011a-local/onboarding-session.tmp
.task011a-local/onboarding-challenges.tmp
.task011a-local/onboarding-evidence.tmp
.task011a-local/profile-update.lock
.task011a-local/profile-update.recovery.json
.task011a-local/profile-update.tmp
```

目录规则必须根锚定为 `/.task011a-local/`。challenge 展示文件只允许两条短期 challenge 与 UTC 过期时间；
challenge 明文不得进入 tracked fixture、日志或 evidence。公开 onboarding evidence 只包含 mode、固定状态、
计数与 SHA-256。私有 session/profile 可保存后续发现所需 ID，但不得提交、打印或复制到工单。

profile 更新组件只允许固定路径和明确 allowlist 字段，逐字节保留用户管理的 App ID/Secret、注释及非托管
行。它必须拒绝 symlink/reparse point、可检测的多 hardlink、超限文件、非 UTF-8、非单行 dotenv、重复
key、插值和未知托管 key，并使用 O_EXCL 锁、content-hash CAS、同卷临时文件、flush/fsync 与原子替换。
Windows ACL 只允许当前用户、SYSTEM、Builtin Administrators 完全控制；Everyone、Users、
Authenticated Users、未知主体、deny ACE、非 full-control ACE、任何非零 inheritance/propagation/inherit-only
flags 或未 protected DACL 一律拒绝；只含 `WRITE_DAC/WRITE_OWNER/DELETE/execute` 的 allow ACE 也必须按
主体与 full-control 精确校验，不能因无 data read/write 而忽略。
7B-2 使用 Python stdlib `ctypes` 调用公开 Win32 API：私有目录通过 `CreateDirectoryW`，敏感文件和空锁通过
`CreateFileW(CREATE_NEW)`，二者都在创建句柄时附带最终 protected DACL；锁的 no-share handle 持有到事务
结束，禁止先写内容再收紧权限或用 PID signal 探活。
POSIX 保持 `O_CREAT|O_EXCL`、可用时 `O_NOFOLLOW`、mode `0600` 与 fsync。任何 owner/ACE/rights、
security descriptor、reparse/hardlink 或 API 结果不能可靠解析时均在写入前 fail closed。

prepare 使用与 profile 更新锁分离的固定 `onboarding-session.lock` 覆盖完整 stage/replace。若任一正式
session/challenge/evidence、recovery 或 temp 已存在，新 prepare 固定报告 recovery/reset required，不得覆盖。
session 最后替换为 commit marker；替换中断会清理全部 staged temp，已落地任一正式文件时还必须删除 session
marker 并保留无敏感值的 recovery marker。后续消费者只有在无 lock/recovery/temp、三个正式文件完整、
challenge 与 session 一致且 evidence 的 session hash/prepare bundle 与 session 一致时才可信任该代。

### 7B-2 固定 Onboarding 入口

用户只需在本机 ignored `.env.task011a.local` 填 App ID/Secret；不得把值发送到聊天或终端。其后固定顺序为：

```powershell
uv run --no-sync python scripts/run_feishu_onboarding.py profile-harden
uv run --no-sync python scripts/run_feishu_onboarding.py discovery-prepare
uv run --no-sync python scripts/run_feishu_onboarding.py onboarding-status
# 用户只在本机查看 .task011a-local/onboarding-challenges.txt，按顺序现场发送两条 challenge。
uv run --no-sync python scripts/run_feishu_onboarding.py discovery-capture
uv run --no-sync python scripts/run_feishu_onboarding.py onboarding-status
# 仅当状态明确为 recovery required 时，由 operator 显式执行：
uv run --no-sync python scripts/run_feishu_onboarding.py recover
```

`profile-harden` 是唯一第一步：外层只验证固定 profile 存在、普通单 hardlink 且 Git ignored；该 mode 不通过
`uv --env-file` 读取 profile，内层先验证 owner/reparse/hardlink，再只设置最终 protected DACL并复检，之后
才允许 CAS updater 读取并写入 `FEISHU_ONBOARDING_ENABLED=true`、`discovery-prepare` 与 bot-info gate。
收紧 DACL 不能证明或抹除此前可能发生的暴露。只有 `discovery-prepare`/`discovery-capture` 由清洗
ambient environment 后的精确 `--env-file .env.task011a.local` 装载；`profile-harden`、
`onboarding-status` 与 `recover` 均不得加载 env-file，调用者也不能传路径。`status/recover` 不需要 App
凭证；profile recovery 在读取任何 profile 内容前仍必须先通过固定路径、owner/reparse/hardlink 与最终 DACL
复检。

`discovery-prepare` 只获取 bot open ID、生成 session/两条 challenge 并提交 prepared generation，成功后
原子切换 profile mode 为 `discovery-capture`。它不访问数据库、不发送消息、不启动生产 worker。用户不得
从 CLI 获取 challenge 明文，只能在本机打开固定 ignored challenge 文件。

`discovery-capture` 的父进程限时监督独立官方 SDK 子进程；子进程只注册 v2
`im.message.receive_v1`，使用官方 `lark.JSON.marshal` 与既有严格 DTO normalization，不复用生产 ingress。
普通消息 ACK/ignore；只有精确 challenge 才进入 app、schema/event/text、user sender、tenant、p2p/group、
同 sender/tenant、明确 bot mention 与时间窗口校验。capture 更新复用同一 session lock/recovery/hash store，
evidence 先替换、session 最后提交。父进程仅用公开 terminate/kill，不读取 SDK 私有连接字段或调用私有 stop；
SDK 无公开初连回调，因此只有合法 challenge 被捕获才证明 discovery 已连接。

### 7B-4 Discovery 冲突诊断

受控真实 discovery 已证明 profile harden、bot-info 与长连接建立，但两次新 challenge 都在第一条匹配消息进入
`FEISHU_DISCOVERY_CONFLICT`；当时公开 evidence 仅为单次 conflict、零 direct/group capture、零 replay，不能
据此声称 discovery 已接通，也不能推断具体失败门禁。下一次受控 capture 前使用本轮新增代码；不得打开或输出
private session、challenge、SDK raw、消息正文或外部 ID 来诊断。

新 conflict 的 ignored 本地公开 evidence 可包含 optional `rejection_reason`，其值只能来自固定 allowlist，覆盖
sender type、header/sender tenant、header/message 时间窗口、mention tenant、app、direct/group chat 结构、
group bot mention set、跨消息 tenant/sender/fingerprint、同 kind 不同 observation、challenge mismatch 与
`unknown_or_normalization`。字段不携带任何实际值；prepared/partial/captured/finalized/replay/expired 均为空，
旧 v1 conflict evidence 无该字段仍兼容。CLI 仍只输出 `FEISHU_DISCOVERY_CONFLICT` 等既有固定状态码，不打印
reason。

普通不匹配文本继续 ACK/ignore 且不写 evidence；匹配 challenge 的结构检查由领域状态机确定 reason，callback
不得自行拼接异常或 payload。规范化失败/未知异常固定 fail closed；同 kind 精确 observation 仍只增加 replay，
不同 observation 才记录对应 conflict。冲突提交后，并发或晚到 callback 不得覆盖已持久化 reason。operator 只可
用固定 reason 选择后续调查方向，禁止修改代码放宽校验以“让 discovery 通过”。

### 7B-5 事件时间有界容差

7B-4 代码用于受控诊断后，下一次真实 capture 的首个固定 reason 为
`header_timestamp_after_callback_now`。同轮公开 HTTPS Date 探针观测到本机与服务端约正 1.2 秒偏差；这只是
该次受控证据，不是飞书时钟的永久保证。领域契约固定使用 5 秒容差，不能从 profile、payload 或环境变量配置：
header/message `created_at` 必须位于 `[issued_at - 5s, callback now + 5s]`，边界包含；超出 1 微秒即分别记录
既有 `*_before_issued` 或 `*_after_callback_now`。

容差不应用于本地 session 时钟：callback `now` 仍必须严格落在 `[issued_at, expires_at]`，不得延长 challenge
TTL、finalize 或 provision 窗口。challenge 为 issued 时才生成的随机短期值，容差只吸收可信飞书服务端时钟与
传输抖动；same app/tenant/sender、direct/group chat、群内明确 @、message/event fingerprint 及其它门禁均保持
原样。operator 不得因本次约 1.2 秒观测继续扩大容差。

### 7B-7 过期 CAPTURED 的显式 re-arm

7B-6 修复 Git common-dir UTF-8 解码后，既有 `CAPTURED` generation 已在开发/Review 期间超过短期窗口；
finalize import probe 因而固定拒绝，而原恢复规则又保护所有 `CAPTURED`，无法安全创建新一代。该状态只能由
operator 显式执行既有 `recover` 处理，不能人工删除 ignored 私有文件。

过期 `CAPTURED` 只有同时满足以下条件才可回收：私有 session/challenge/evidence 是完整且一致的已提交
generation；store 的可信 UTC 已达到 `expires_at`；固定本地 profile 在 profile 独占锁内精确证明
`FEISHU_LIVE_MODE=discovery-capture`；且不存在 profile temp/recovery 或可续交的 onboarding finalize
journal/temp。未过期、`provision`/未知/缺失 mode、profile snapshot/ACL/lock 失败、generation 漂移、
`FINALIZED` 或任何可续交 finalize 状态均不得清理。

协调器必须先执行 profile updater 的既有 recovery，再在 onboarding lock → profile lock 的固定顺序下复验 mode，
并持续持有 profile lock 直到 generation 清理完成，避免 mode 检查与回收之间的 TOCTOU。profile-first 崩溃若已
恢复到 `provision`，只能保留 `CAPTURED` 供 finalize recovery/replay，不能按过期 discovery generation 丢弃。
成功回收只恢复“可重新 `discovery-prepare`”的本地条件，不表示已经重发 challenge、完成 finalize、连接数据库或
完成飞书 E2E。

`recover` 只在 operator 显式执行时清除无法判定胜出的 incomplete generation、明确
`CONFLICT/EXPIRED` generation，可信 UTC 已超过 `expires_at` 的 `PREPARED/CAPTURING` generation，或满足
上述全部 proof 的过期 `CAPTURED`；有效窗口内的 `PREPARED/CAPTURING/CAPTURED` 以及所有 `FINALIZED` 不得
覆盖。session/profile writer 全程持有 OS 独占
handle/lock；recover 只有取得同一 lock 文件的非阻塞独占所有权后才能回收 stale empty/partial lock，活跃、
拒绝访问或未知状态一律 fail closed，禁止 PID signal、mtime 推断或无条件 unlink。recover 同时处理 onboarding
与 profile update journal；不猜测或合并两代。supervisor 到 challenge `expires_at` 时必须原子提交
`EXPIRED` session/evidence，若自身 deadline 更早只返回固定 timeout。即使 capture 从未启动或已停止，
`onboarding-status` 也使用 store 的可信 UTC 在同一锁内把已过期 PREPARED/CAPTURING 原子转为 EXPIRED；它
不得回收 active/stale lock，也不得覆盖 CAPTURED/FINALIZED。`onboarding-status` 只返回固定状态码；过期
`CAPTURED` 的 re-arm 仍必须由 operator 显式 `recover` 发起。
所有命令 stdout/stderr 只允许单一固定
`FEISHU_*` code。Round 7B-2 只完成代码和 synthetic/离线证据，尚未读取真实 profile、调用 bot-info、建立
真实 SDK 连接或捕获挑战；这些真实步骤必须在独立 Review 后进行。

7B-3 的数据库解析若零候选，固定报告缺少目标；若多候选，固定报告歧义。不存在唯一有效 S1 scope 时，
必须登记独立治理任务，不得自动创建 scope、复制 S2 scope、回退 S2 或猜 UUID。业务 TenantRow key 与
飞书 tenant key 属于不同命名空间，禁止直接比较。

真实只读诊断已确认固定本机测试库当前没有 active tenant/user/S1 scope/valid S1 principal，finalize 因而固定
target missing。该门禁由独立 `TASK-011B` 处理：只允许显式无参数 CLI 在同一受控测试库单事务建立独立
synthetic public-S1 principal，并在提交前复用全局唯一 resolver 与共享授权 evaluator。不得修改 local-MVP S2、
不得在 finalize 内隐式 seed、不得猜 UUID；TASK-011B 真实执行和 Review 通过前不要重试 onboarding finalize。

TASK-011B 唯一入口无参数、默认不运行；调用者不能提供路径、DSN 或 role：

```powershell
uv run --no-sync python scripts/bootstrap_feishu_public_s1.py
```

入口只复用固定 TASK-003 resolver/allowlist，Windows 在 coroutine 前安装 Selector policy，并使用 migration URL
连接精确 loopback 测试库。事务先核对实际 database/address，再取得固定 transaction advisory lock，完整判定
五类行“全无或全精确”，最后以同事务全局唯一 S1 resolver 证明授权后提交。输出只能是
`FEISHU_PUBLIC_S1_BOOTSTRAPPED`、`FEISHU_PUBLIC_S1_REPLAYED` 或
`FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED`。该命令不读取 TASK-011A profile/CAPTURED 状态、不执行 finalize/provision，
也不提供 delete/update；真实运行仍须独立 Review 明确授权。

### 7B-3B 固定 Finalize 入口

`onboarding-finalize` 不接受路径参数，也不搜索 profile。外层仅从当前 worktree 的 resolved Git common dir
锚定 original checkout 根，并只检查该根精确 `.env.task003.local` 的普通文件、非 reparse、单 hardlink、
大小与 Git ignore 边界。该文件绝不能作为 `uv --env-file` 参数；专用 reader 只读取并映射：

Windows 上解析 Git common dir 必须以 bytes 捕获
`git rev-parse --path-format=absolute --git-common-dir`，再按 UTF-8 strict 解码，不得使用当前代码页的
`text=True`。只允许单一非空路径及 Git 正常的唯一末尾 LF；BOM、NUL、CR、内嵌/多余 LF、非 UTF-8、stderr
或 nonzero 均固定 `FEISHU_TASK003_PROFILE_INVALID`。解码后仍须由 resolver 证明名称精确为 `.git` 且目录存在，
禁止 locale fallback、路径搜索或宽松替代。

```text
TEST_DATABASE_MIGRATION_URL -> DB_MIGRATION_URL
TEST_DATABASE_URL           -> DB_URL
TEST_DATABASE_RUNTIME_ROLE  -> DB_RUNTIME_ROLE
```

读取 TASK-003 前必须先完成一次固定内层 gate probe：只由已加固的 TASK-011A profile 验证 live verify、
onboarding、mode、App ID 形状及 worker/outbound 停止状态，并由私有 store 证明 generation 是未过期的完整
CAPTURED；该 probe 不访问任何 `DB_*`。只有固定返回 `FEISHU_ONBOARDING_FINALIZE_IMPORT_READY` 后，外层
才可读取三项 allowlist 并启动正式 finalize 内层。普通 CAPTURED 到达 `expires_at` 后必须在 loader 前拒绝，
即使 profile mode 已为 `provision` 也不能单独构成豁免。

唯一的过期 CAPTURED 豁免是已发生 profile-first replace 的可证明崩溃重放：probe 必须同时验证精确 recovery
marker、temp/official evidence、CAPTURED/FINALIZED session、counts/candidate/profile hash 与 generation
一致，并原子读取已加固 TASK-011A profile，确认完整 hash 与 journal 相等且 mode 精确为 `provision`。
缺失/篡改 journal、部分匹配或 profile 漂移均保持零 TASK-003 读取。已 FINALIZED generation 只有在 profile
hash 和 mode 同样精确匹配时返回 replay-ready；外层直接映射为 `FEISHU_ONBOARDING_FINALIZE_REPLAYED`，不读取
TASK-003，也不启动数据库 finalize 内层。probe 不把 profile 值带入输出。

其余合法 dotenv 行逐行跳过且不进入内存返回对象、环境、日志、异常或 evidence。受控 key 缺失/重复、
插值/续行、多行、非 UTF-8、超限或不安全路径均固定失败。两个 DSN 与 role 必须通过 TASK-011A 专用
`127.0.0.1/imaging_business_test`、`postgresql+psycopg`、当前运行时支持的 `sslmode` 白名单、无 fragment 与 role 格式
门禁；不得使用裸 Alembic。

固定命令为：

```powershell
uv run --no-sync python scripts/run_feishu_onboarding.py onboarding-finalize
```

Windows 上该固定脚本的所有 `--inner` async mode 必须在创建 coroutine 或调用 `asyncio.run` 前，由入口显式
安装 `asyncio.WindowsSelectorEventLoopPolicy()`；不得在模块 import 时修改全局 policy。Windows 缺少该公开
policy 或安装失败时只输出固定 `FEISHU_ONBOARDING_OPERATION_FAILED` 并停止，不能进入数据库/网络逻辑或输出
异常正文。非 Windows 不创建、不安装 Windows policy，保持平台默认行为。该边界用于兼容 Python 3.12 下
psycopg async 与 Windows event loop；不改变 DSN、目标库、授权、CAPTURED/finalize 或其它安全门禁。

该命令要求 discovery generation 已完整 `CAPTURED`，profile 中 App ID 与 captured expected app 精确一致、
live verify/onboarding gate 为 true、worker/outbound 为 false。数据库只读事务按 distinct
`(tenant_id,user_id,permission_scope_id)` 解析唯一当前有效 S1 principal，并复用生产授权 evaluator；零候选
输出固定 missing，多候选输出固定 ambiguous。候选查询前必须在同一只读事务核对
`current_database()/host(inet_server_addr())/current_user`：数据库精确为 `imaging_business_test`、地址精确为
无掩码 `127.0.0.1`、role 精确等于导入值；错误库、其它地址、`/32`、空值、role 漂移或 SQL 异常均固定拒绝。
成功以 profile CAS 先原子写入 discovery 外部 ID、唯一内部
UUID、三项 DB 配置及 public-S1/provision gate，再以同一 generation 的 session-last 提交 FINALIZED。
profile 已精确替换但 session 尚为 CAPTURED 时，重放可补交 FINALIZED；FINALIZED 的精确重放返回固定 replay
状态。只有具备同代 FINALIZED temp/evidence、profile 精确 hash 与旧 CAPTURED/FINALIZED commit marker 的
中断 finalize journal 才可继续完成；恢复始终沿用该 marker，按 evidence→session 的顺序续交，并只在两份
official 文件全量复检一致后移除 marker，不存在 cleanup 后重建 journal 的空窗。任何 counts/session/candidate/
profile hash 漂移、部分匹配、不同 generation/hash 或其它 lock/recovery 冲突均停止，不覆盖或拼接两代。

成功只表示本机 ignored profile 已准备好；不会自动执行 migration、`provision`、`preflight`、
`connection-smoke`、worker、outbound 或消息发送。公开 CLI/evidence 只含固定状态、计数和 hash，不含原始
ID、UUID、路径、DSN、role、URL 或凭据。

### Round 8A 数据库 SSL mode 同步与历史 FINALIZED reconcile

TASK-003 allowlist reader 必须在两个 URL 都通过固定 TASK-011A 测试库目标校验后，分别取得唯一显式
`sslmode`；当前只允许 `disable/prefer/require/verify-ca/verify-full`，`allow` 因既有 `DatabaseSettings` 与 Feishu
worker runtime 不支持而在导入前 fail closed。URL 未提供该参数时有效值固定为 `require`。migration/runtime
的有效值不一致时固定 fail closed，
不得选择其中一个、读取 ambient `DB_SSL_MODE` 或保留模板默认值。导入环境固定包含三项 DB 配置和派生后的
`DB_SSL_MODE`；所有 repr、异常和 CLI 输出仍为脱敏固定码。

历史 FINALIZED generation 若只遗留了不同的、运行时支持的 `DB_SSL_MODE`，使用固定无参数入口：

```powershell
uv run --no-sync python scripts/run_feishu_onboarding.py onboarding-reconcile-db-ssl
```

该入口默认关闭，只接受安全 ignored profile、同一 FINALIZED generation、`provision` mode、live/onboarding
gate=true、worker/outbound=false，以及与固定 TASK-003 allowlist 精确一致的三项 DB 字段。它在既有
`onboarding lock -> profile lock` 顺序下，以 finalized profile hash 做 CAS，只替换 `DB_SSL_MODE`，然后沿用
evidence-first、session-last journal 把新 profile hash 绑定回同一 generation。profile replace 后宕机、
evidence/session replace 中断与 exact replay 都只能续交这一代；其它任意字节、DB 字段、mode、lock、journal
或 generation 漂移均固定失败。固定成功码为 `FEISHU_ONBOARDING_DB_SSL_RECONCILED`，精确重放为
`FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED`。该命令不运行 provision、数据库、SDK、worker 或网络。

### Round 8B Live verifier 的 Windows event loop

受控操作已取得一次 `FEISHU_ONBOARDING_DB_SSL_RECONCILED` 和一次精确
`FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED`；后续 `provision` 已越过配置层，但仅返回固定
`FEISHU_PROVISION_FAILED` 且没有 provisioning evidence。当前 Windows 默认 Proactor event loop 与 psycopg
async 不兼容，而 live verifier 的旧 inner 入口在未安装 Selector policy 时直接调用 `asyncio.run`。

Round 8B 只修正该入口：`scripts/verify_feishu_live.py` 在 Windows 上必须先构造并安装公开
`WindowsSelectorEventLoopPolicy`，之后才创建 coroutine 并调用 `asyncio.run`。policy 不可用、构造失败或安装
失败时只返回 `FEISHU_LIVE_OPERATION_FAILED`，不得进入数据库、HTTP 或 SDK 路径，也不得输出异常正文。非
Windows、outer launcher 的精确 profile/环境清洗/child status allowlist、provision repository、mapping、权限和
网络语义均不改变。截至 Round 8B 收口时，该修复只有离线 synthetic 证据，真实 provision 尚待独立 Review 后
受控重试。

离线证据已覆盖 Windows factory → set → runner 顺序、非 Windows 零 policy 操作、policy 缺失/构造/设置失败
不进入 async runner，以及 CLI 仅输出固定失败码；live verifier/outer launcher 组合定向为 36 passed，完整
Feishu 离线矩阵为 401 passed、24 skipped，默认全量为 987 passed、100 skipped。该轮证据当时不等于真实
provision 已恢复，也不改变后续 preflight、connection smoke、worker 或消息 E2E 门禁。

### Round 8C Provision → Preflight 本地 phase transition

真实受控 provision 已取得一次 `FEISHU_PROVISIONED` 和一次精确 `FEISHU_PROVISION_REPLAYED`；脱敏
provision evidence 为 passed，expected/reused mappings 均为 3。provision 成功不会自行修改 live mode，直接运行
preflight 会因 profile 仍为 `provision` 而固定失败。operator 不得手工编辑 ignored profile；必须先运行固定本地入口：

```powershell
uv run --no-sync python scripts/run_feishu_live_profile.py prepare-preflight
```

outer 只接受该无参数 phase 命令，并复用精确 `.env.task011a.local`、Git ignore、普通非 reparse 单 hardlink、
ambient environment 清洗及 `uv --env-file` 边界。inner 要求 live/onboarding gate=true、worker/outbound=false，
并同时验证 provision 与 preflight 配置可解析为同一 target；migration/runtime URL 与 role 还必须通过固定
loopback `imaging_business_test` 门禁，两个 URL 的有效 SSL mode 必须一致并等于 `DB_SSL_MODE`。随后只读取固定 ignored
`tests/artifacts/task011a-live/provision.json`。evidence 必须是严格 Schema、passed、provisioned/replayed，mapping
计数与当前 target 守恒且 `target_sha256` 一致。未知字段、旧 target、失败状态、路径/编码/大小/链接或其它计数
漂移均 fail closed。

入口还必须从 `OnboardingPrivateStore` 读取完整且内部一致的 FINALIZED session/evidence，并确认 App ID 与
`profile_sha256`。它先恢复可证明的既有 profile journal，再在 profile lock 内以 snapshot hash 做 CAS：首次
`provision` 的完整字节 hash 必须等于 FINALIZED hash；exact replay 时，仅把当前 `preflight` mode 反向恢复为
`provision` 后的完整字节 hash 必须等于该 hash。任何 DB、ID、Secret、注释、换行或非托管字节漂移均失败；
首次只改 mode，exact replay 不写文件。onboarding FINALIZED generation 不变。公开输出只允许
`FEISHU_LIVE_PROFILE_PREFLIGHT_READY`、`FEISHU_LIVE_PROFILE_PREFLIGHT_REPLAYED` 或固定失败码；该入口不运行
preflight、数据库、HTTP、SDK、worker 或网络。取得 READY/REPLAYED 后，才可独立运行下方 preflight。

2026-08-12 的真实受控执行中，`prepare-preflight` 连续两次均固定返回
`FEISHU_LIVE_PROFILE_PREFLIGHT_REPLAYED`。这只能证明各次执行时 profile 已处于 preflight 状态，且反向
predecessor 可证明属于同一 FINALIZED generation，不能据此推断首次 phase 切换发生的原因。随后独立运行
`run_feishu_live_verify.py preflight`，exit 0、固定返回 `FEISHU_PREFLIGHT_PASSED`，并生成 ignored preflight
evidence；未记录 hash、ID、路径或凭据内容。

### Round 8D Preflight → Connection Smoke 本地 phase transition

本次真实受控 preflight 已固定返回 `FEISHU_PREFLIGHT_PASSED` 并生成本机 ignored preflight evidence；只有
取得该结果后，operator 才可运行：

```powershell
uv run --no-sync python scripts/run_feishu_live_profile.py prepare-connection-smoke
```

outer 继续只接受无路径参数的固定命令、精确 `.env.task011a.local` 与环境清洗边界。inner 复核完整一致的
FINALIZED onboarding generation、App ID、TASK-011A 专用测试库 target/runtime role/SSL mode，并使用与 Round 8C
相同的 bounded fd snapshot、UTF-8 strict、普通非 reparse、单 hardlink、父目录与 Git ignore 门禁读取固定
`preflight.json`。evidence 必须是严格 `task011a.feishu-live.v1`、`mode=preflight`、passed、
`FEISHU_PREFLIGHT_PASSED`，revision 精确为 `0010_task011a_public_s1_audience`；expected/active mappings 必须与
当前 target 一致，grant checks/valid grants 均为 42，其余计数为零，且只允许当前 target hash。

transition 先恢复可证明的既有 profile journal，再在 profile lock 内做完整字节 CAS。首次只接受
`preflight,false,false`，并证明将 mode 反向恢复为 `provision` 后的完整 profile hash 等于 FINALIZED hash；随后
一次原子替换只改为 `connection-smoke,true,false`。exact replay 只接受该目标 phase，反向恢复
`provision,false,false` 后证明同一 FINALIZED hash，不再写文件。任何 DB、ID、Secret、注释、换行、非托管行或
其它 phase 字节漂移均固定失败；onboarding generation 不更新。公开输出只允许
`FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_READY`、`FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_REPLAYED` 或固定失败码。
该命令本身不启动 worker/SDK、不连接数据库或网络；成功后仍须独立运行下方限时 smoke，进程存活只能记为
INCONCLUSIVE，不能冒充已连接。

唯一操作入口如下；它只检查固定 profile 路径存在且被 ignore，不打开文件，然后把该相对路径作为
`uv --env-file` 参数交给内层 verifier：

```powershell
uv run --no-sync python scripts/run_feishu_live_verify.py provision
uv run --no-sync python scripts/run_feishu_live_profile.py prepare-preflight
uv run --no-sync python scripts/run_feishu_live_verify.py preflight
uv run --no-sync python scripts/run_feishu_live_profile.py prepare-connection-smoke
uv run --no-sync python scripts/run_feishu_live_verify.py connection-smoke
uv run --no-sync python scripts/run_feishu_live_verify.py message-evidence
uv run --no-sync python scripts/run_feishu_live_verify.py disable
```

外层进程在启动内层 `uv` 前会复制并清洗环境：大小写不敏感地移除 `APP_*`、`FEISHU_*`、`DB_*`、
`DATABASE_*`、`POSTGRES_*`/`PG*`、`TEST_DATABASE_*`、Dify/TranAI/local-MVP 变量、全部 `UV_*`
环境覆盖，以及 `PYTHONPATH/PYTHONHOME`
等 Python 注入变量；仅保留 PATH、SystemRoot、临时目录等操作系统/进程启动所需值。随后只有命令行中
精确的 `--env-file .env.task011a.local` 负责装载配置。父 PowerShell、服务管理器或调用方预设的 mode、
Secret、target ID、数据库 URL、`UV_ENV_FILE/UV_NO_ENV_FILE` 均不能覆盖专用 profile，也不会传给内层。

没有该精确 profile 时只允许输出 `FEISHU_PROFILE_NOT_PROVISIONED`；profile 未被 ignore 时输出
`FEISHU_PROFILE_NOT_IGNORED`。所有 mode 还必须与 profile 内 `FEISHU_LIVE_MODE` 精确一致，否则
fail closed。CLI 只输出单个固定 `FEISHU_*` 状态码，不输出路径、配置值、异常正文或响应。

`provision`/`disable` 必须保持 `FEISHU_WORKER_ENABLED=false` 且
`FEISHU_OUTBOUND_ENABLED=false`，并使用受控 owner/migration 连接。provision 在一个事务中按
app -> identity -> 可选内部群 binding 执行 create-once：不存在则建立，全部字段精确一致且 active
则幂等复用；任一已有行不一致或 disabled 均整体回滚，绝不覆盖、rewire 或扩大 runtime grants。
disable 只把同一精确目标标记为 disabled，可重复执行，但不删除或改绑事实。若 operator 未提供 bot
`open_id`，只有显式 `FEISHU_PROVISION_FETCH_BOT_INFO=true` 时才可用 App Secret 临时获取 tenant
token 并调用官方 `GET /open-apis/bot/v3/info`；token、raw response 与 URL 不写入 evidence，其他 mode
不读取 App Secret。该可选网络步骤也不会修改飞书权限、发布版本、创建群或发送消息。

第 7B-3A 轮新增默认 false 的 `FEISHU_TENANT_S1_PUBLIC_ENABLED`。false 对应 app audience
`mapped_only`，public user/scope 必须为空；true 对应 `tenant_s1_public`，并把同一受控 target 的内部
user/scope 作为 app public principal 绑定。provisioning 不创建 User、UserRole、Role、scope 或额外 identity，
只在当前数据库已证明 tenant/user/scope active、scope 当前有效且为 S1，并至少有一条当前有效 active
UserRole 关联 active Role 后才允许绑定。audience/public user/public scope 全部参与 exact replay 与 mismatch
检查；既有 app 不会因 migration 或默认配置自动扩大 audience。

运行时每条消息重新验证同一完整授权链并返回数据库实际、排序去重的 role codes。显式 identity row 若
disabled、字段不一致、撤权或过期会固定拒绝，不能回退 public；只有完全没有显式 row 且 app audience 为
`tenant_s1_public` 时才允许 public fallback。跨 tenant、bot/app sender 在 principal query 前拒绝；群聊还须
先通过 active internal chat binding 与明确 bot mention。accepted ingress 保存
`principal_source=explicit_identity|tenant_s1_public`，拒绝/忽略不得保存 source。disable app 会同时关闭
public fallback；runtime 对既有 6 张飞书表的 42 项 grant 期望不变，不新增 mapping 写权限。

`preflight` 必须在 outbound=false 下验证 revision 精确为
`0010_task011a_public_s1_audience`、内部目标有效、app/identity/可选群 mapping 精确 active、当前连接角色
与 `DB_RUNTIME_ROLE` 一致，并逐项验证 runtime 仅拥有 mapping SELECT、ingress/delivery
SELECT+INSERT+UPDATE、attempt SELECT+INSERT。对 6 张表逐一检查 PostgreSQL 全部 7 种 table
privilege：`SELECT/INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER`，共 42 项；期望集合外全部必须
为 false，因此所有表均无 DELETE/TRUNCATE/REFERENCES/TRIGGER，attempt 也无 UPDATE。

`connection-smoke` 先通过同一 preflight，再要求 `FEISHU_WORKER_ENABLED=true`、outbound=false，父进程
在 `1..60` 秒内监督既有 worker 子进程并用公开操作系统 terminate/kill 收尾。子进程提前退出记为
`FEISHU_CONNECTION_FAILED`；限时内持续存活只能记为 `FEISHU_CONNECTION_INCONCLUSIVE`，因为官方 SDK
没有公开首次连接成功回调。不得读取 `_conn/_conn_url`、调用 `_disconnect`、提高 SDK 日志级别，或把
进程存活冒充连接成功。

2026-08-12 的真实受控执行中，`prepare-connection-smoke` 首次固定返回 READY、精确重放固定返回 REPLAYED；
限时 smoke 固定返回 `FEISHU_CONNECTION_INCONCLUSIVE`，本机 ignored evidence 已生成。这只证明 worker 在监督
窗口内未提前退出且已被父进程清理，不是官方初连成功证据。

### Round 8E Message E2E 会话与前台监督

真实 message E2E 禁止手工编辑 profile。只有 connection-smoke evidence 已严格验证后才可运行固定
`prepare-message-e2e`；它生成一代不延长的短期 direct/group challenge，在私有目录中以最终 ACL 与原子提交保存，
并把 profile 原子转换为 `message-evidence,true,true`。本地 `live-challenges.txt` 是唯一展示入口；群挑战必须先
明确 `@机器人` 再发送精确文本。CLI 与公开 evidence 不输出 challenge、ID、消息正文或凭据。

随后固定 `run-message-e2e` 以前台父进程同时持有并监督飞书 worker 与无 HTTP formal dispatcher companion，持续只读
检查已提交的 direct/group formal 与卡片投递事实。formal companion 只把 original checkout 中固定、ignored、私有 ACL
的 `.env.task005c.local` 作为 `uv --env-file` 参数，当前进程不得打开、解析或输出该文件；子进程必须先从数据库证明与
飞书 active public-S1 mapping 使用同一受控库、tenant、principal。两路都通过才写脱敏 `message-evidence.json` 并 PASS；
等待到期返回 INCONCLUSIVE；任一子进程早退、
数据库/evidence 异常返回 FAILED。正常、失败、超时与 Ctrl-C 均执行 terminate、有限等待和必要时 kill，并关闭
数据库 engine；最外层同样持有独立进程组并在中断时清理 inner 及两个 descendants，不创建后台 PID。停止 supervisor
不等于 profile 回滚，真实运行后必须显式运行固定 `rollback-message-e2e` 关闭 outbound、恢复 connection-smoke
predecessor 并清理短期 generation。Round 8E 开发阶段仅使用 synthetic/Fake，尚未执行这些真实入口。

独立 Review 通过后，受控执行顺序为：

```powershell
uv run --no-sync python scripts/run_feishu_live_profile.py prepare-message-e2e
# 首次运行或 ACL 状态变化后，以固定命令加固 original checkout 的 formal profile；命令不读取其内容
uv run --no-sync python scripts/run_feishu_message_e2e.py harden-formal-profile
# operator 只在本机查看 challenge，随后先启动并保持下面的前台 supervisor
uv run --no-sync python scripts/run_feishu_message_e2e.py run-message-e2e
# 在 supervisor 的监督窗口内分别发送到飞书单聊与内部群，群内先明确 @机器人；不得复制到 Codex 对话/日志/Git
# supervisor 返回后，无论 PASS/FAILED/INCONCLUSIVE 都显式回滚
uv run --no-sync python scripts/run_feishu_live_profile.py rollback-message-e2e
```

`run-message-e2e` 必须保持前台；不要用 `Start-Process`、后台 PID 文件或服务包装绕过父进程清理。Ctrl-C 只中止
本次监督并清理两个 runtime；随后必须执行上述 rollback。若两分钟内无人发送挑战或确认继续，也应 Ctrl-C 后立即
rollback，不得让 outbound/worker 留在启用状态。

不得在 supervisor 启动前发送 challenge：worker 仅在 `run-message-e2e` 的前台监督周期内运行，提前发送不能作为
可接收证据。formal companion profile 的 ACL harden 只接受 Git common-dir 锚定的固定 `.env.task005c.local`，先验证
regular/non-reparse/single-link/size/ignored/owner，再复用受控 DACL 原语；输出仅为固定 HARDENED/REPLAYED/FAILED。
2026-08-13 受控本机执行未读取 profile 内容：首次固定返回 `FEISHU_FORMAL_PROFILE_ACL_HARDENED`，随后 resolver
固定验证为 PASSED；精确重放固定返回 `FEISHU_FORMAL_PROFILE_ACL_REPLAYED`。这只关闭 formal companion 的本地
ACL 门禁，不表示 worker、dispatcher 或真实消息 E2E 已通过。

同日真实 `run-message-e2e` 两次在发送 challenge 前后固定返回 FAILED；关键一轮在 supervisor 稳定约 10 秒后只发送
direct challenge，尚未发送 group 即失败并安全 rollback。脱敏诊断固定得到 `InterfaceError`、无 SQLSTATE、帧为
`list_projectable_ingress_ids`，formal dispatcher 同期保持存活。根因是 Selector policy 只安装在 supervisor inner；
新建的 `python scripts/run_feishu_worker.py` 子进程不会继承父进程 policy，仍用 Windows Proactor 创建 bridge loop，
outbound=false 的 connection smoke 未触发 PostgreSQL polling，message-evidence,true,true 的首次 direct 提交后才暴露。
修复后 worker 脚本必须在任何 worker/runtime import 前安装 `WindowsSelectorEventLoopPolicy`；失败只输出固定
`FEISHU_WORKER_EVENT_LOOP_POLICY_FAILED`，不得进入 SDK/DB。该 `InterfaceError` 不是带 SQLSTATE 的瞬时数据库错误，
禁止以宽泛重试掩盖。accepted ingress 必须先成功 commit 再 wake outbound，commit 失败不得 wake；出站仍只读取已提交
PostgreSQL 事实。此修复尚待新一代 challenge 的真实 message E2E 复测，历史 generation 已 rollback，不得复用。

受控复测还证明 p2p Job 在 attempt=1 完成，而 group 的 initial/final card 已投递后，Job 在 attempt=2 以固定
`DIFY_POST_ALREADY_STARTED` 失败。该码来自本地 DifyTurn 防重，不是 p2p/group 串线或上游可重试响应：上一监督周期
终止时一次性 POST 已进入 `dispatching`，Job 租约随后被重领。现在重领处理看到同一 turn 已非 `pending` 时禁止再次
POST，并把 fenced Job 原子终结为 `dead/DIFY_DISPATCH_OUTCOME_UNKNOWN`；turn 保留 `dispatching`，最终卡显示处理未完成，
等待受控人工核对。禁止手工把该状态改回 queued、重复创建 Command 或盲目重试 Dify。

supervisor 发现任一路唯一 Job 已存在但 final delivery 尚未形成时，只授予一次固定 120 秒 formal drain。该上限覆盖
单 worker 串行处理两条 challenge 的两次 45 秒 gateway timeout，并保留 30 秒让正式终态与最终卡片落地；成功时仍会提前
结束。drain 到期仍未齐全时返回 `INCONCLUSIVE` 并执行既有清理。公开
message-evidence 是技术 challenge 的飞书 transport/formal/card 闭环证据：direct/group 各自唯一 Job 必须进入
可审计终态，且卡片事实完整。Job `succeeded` 或带固定安全 error code 的 `failed/dead` 都可证明该技术闭环；
公开 evidence 分列 terminal/succeeded/failed 计数，不记录 error code 原值或异常内容。这不把业务失败卡冒充为问答成功；
领导演示的自然语言知识问答/AG23 仍必须 Job `succeeded`、授权结果与 Citation/边界齐全。该修复尚未真实复测，
下一轮必须生成新 challenge，不能复用历史消息。

2026-08-13 的受控技术 challenge 聚合证据为：p2p/group 均 accepted/command_submitted、formal attempt=1 且
final card delivered；Job 分别以固定 `DIFY_STREAM_INVALID` 与 `PROVIDER_FAILURE` 终结，supervisor 因当时要求
Job succeeded 而返回 `INCONCLUSIVE`，随后已无条件 rollback。该证据不包含 ID、正文、provider raw 或凭据；
它证明传输与失败卡闭环，不证明 Dify 语义回答成功。`DIFY_STREAM_INVALID` 是符合白名单的 DomainError
安全码；历史 `PROVIDER_FAILURE` 是 generic/unsafe-code fallback，无 raw 审计时不得追溯猜测。新实现只允许代码中
有限枚举的 Dify/provider/repository 安全码原样持久；任意未知大写码或仅前缀相似的码均不可信。gateway 返回前/后的
未知或非枚举失败分别归类为固定 `COMMAND_PROCESSING_FAILED`/`OUTPUT_PROCESSING_FAILED`，并在持久前按同一
有限枚举再次校验；失败消息、details 与异常内容不保存。

Round 8H 的新一代受控复测已无条件 rollback：内部群原生明确 @ 的 AG23 请求为
accepted/command_submitted，formal Job 在 attempt=1 以固定
`DIFY_FORMAL_OUTPUT_SHAPE_INVALID` 终结，Dify turn 无 capability/intent/result binding，最终失败卡在
attempt=2 delivered。该证据证明飞书 transport/formal/卡片链路通过，只把阻塞缩小到正式 Dify 业务分支
的 `workflow_finished/output` 形状；旧固定码同时覆盖重复 workflow-finished、workflow data、outputs 和
`answer` 字段四类门禁，不能据此猜测线上具体原因。Round 8H 将它们拆为四个有限脱敏码，仍不持久
reason、raw、ID 或异常文本。

同日主 Review 对企业页面只读核验：页面显示已发布 3 天，当前草稿自动保存；该页面时态不证明已发布
版本代码等于草稿。当前草稿 node22 的输入精确为 `20.body`、`21.text`、`02.turn_ref`、`02.intent` 与
`20.status_code`，唯一输出 `result`，99B 绑定 `22.result`。仓库 v4 蓝图新增同签名的纯标准库
`task005c_business_output_wrapper.py`：严格校验工具 body/HTTP 状态/权威 turn 与 intent，只复制工具拥有的
`resultRef/contextUpdates`；node21 文本仅做大小校验后整体丢弃，其中任何私有 reasoning 均不会进入输出；业务正文继续由 FastAPI 从
授权 PostgreSQL snapshot 重建。该 artifact 尚未写回或发布企业 Dify，下一次真实 AG23 仍必须 Job
`succeeded` 才算领导演示通过。

受控实测曾在 direct 已完成、group 仍处于首轮 formal `running/retrieving` 时因某一 child 早退而返回通用 FAILED；历史运行的
stdout/stderr 已按安全契约丢弃，不能事后猜测退出角色。现在 supervisor 以固定角色和成功/失败类别输出
`FEISHU_LIVE_MESSAGE_E2E_WORKER_*` 或 `FEISHU_LIVE_MESSAGE_E2E_DISPATCHER_*`，不输出 returncode、异常或业务值。官方 SDK
client 显式启用 `auto_reconnect=True`：短暂断线留在 SDK 内重连，handler 失败只触发该事件重推；`start()` 正常返回仍视为
异常进程终止。E2E supervisor 对整个 worker 进程最多重启一次，复用 PostgreSQL 幂等事实与平台 stable UUID；不重启 formal
dispatcher。worker 早退且已有 formal Job 时，健康 dispatcher 保持原进程完成当前 claim，replacement worker 负责最终卡片；
若 worker 重启后仍失败，则先在既有单次 drain 内避免中断 in-flight formal，再返回固定 worker 失败码。dispatcher 早退不做
自动重启，避免对 durable `dispatching` turn 二次 POST；按 outcome-unknown/人工核对边界处理。任何结果后仍须显式 rollback。

`message-evidence` 只读 PostgreSQL 已提交事实。operator 不生成 nonce、不编辑 profile；`prepare-message-e2e` 在私有
文件中生成两个不同的 32..64 位小写十六进制 nonce、UTC issued-at 与 `30..900` 秒窗口（默认 300 秒）。operator
只从本地展示文件分别把精确文本发送到飞书单聊和内部群，群内必须先明确 @机器人：

```text
TASK011A-LIVE-DIRECT:<direct nonce>
TASK011A-LIVE-GROUP:<group nonce>
```

群消息必须明确 `@机器人`。工具只计算内容和 message ID 的 SHA-256，并只匹配 issued-at 之后的事实；
每个 challenge 必须恰好匹配一个显式
`status=command_submitted`、`decision_code=accepted`、`message_type=text` 的 ingress、一个 formal
Job/Command、一条 initial card binding，delivery 必须为 final/delivered。attempt 必须先有成功
`initial_reply_and_card`，再有投影版本严格更高的成功 `update_card`；最后一次成功必须是与 final delivery
版本一致的 update，序号、投影版本和 initial-to-update 操作均追加且单调。重复投递后仍只能存在同一 ingress/command/card；
相同 challenge 被作为两个新消息发送、缺失 final、多个事实或 attempt 乱序均输出固定失败码。工具不发送
challenge，不猜 message/chat ID，也不重跑 formal Command、Dify 或评分。

严格 evidence 只写入已 ignore 的 `tests/artifacts/task011a-live/` 固定文件，最大 8 KiB，采用临时文件
原子替换并设置本机 owner-only 文件模式；Windows 执行机还必须依赖仓库目录 ACL。Schema 只包含 mode、
固定 outcome/status、revision、计数和 SHA-256，不含 App Secret、token、tenant/open/chat/message 原值、
原始事件/响应/URL、正文或个人路径。不要把该目录提交、复制进工单或当作业务事实库。

## Round 8I 正式 Tool ingress 与领导卡片

2026-08-13 的受控真实 AG23 重测已通过：内部群原生明确 @ 入站、formal Job、Dify
`score_query/score_overview`、授权 `base-tier-result.v1` 与最终绿卡均形成完整事实，CN5C 两个有效轮次
均显示基础档位 100，边界仍为“基础档位，不含未具备变量的扣分项”。重测后 message-evidence profile
已 rollback，loopback ingress、临时 tunnel 进程和状态均已停止/移除。该结果证明本次受控领导演示链路，
不授权 S2+、完整 KEI/KEP、最终总分或报告发布，也不等于永久启用临时 ingress。

正式 Tool ingress 必须继续使用显式 `dify_tool_ingress_formal` profile，默认 profile 不读取数据库或凭据。
入口启动后从 PostgreSQL 唯一 active `tenant_s1_public` app binding 派生 tenant/user/S1 scope，并复用完整
UserRole/Role 授权链；禁止在 profile 中手工指定或覆盖 principal。零个/多个候选、inactive/expired/non-S1、
实际数据库/loopback/runtime role 不匹配均拒绝启动。Windows 必须在 app/runtime 构造前安装 Selector policy。

Dify node20 更换临时 Tool ingress 地址时必须执行以下完整替换，禁止在旧字符串后追加：

1. 选择 node20 的 base URL 字段，删除旧值后完整粘贴新 base URL；不要把真实 URL写入聊天、文档或日志；
2. base URL 必须不带尾斜杠；保留原有动态 `/tool_path` 变量绑定，且该变量必须恰好带一个前导斜杠，禁止
   把某一具体工具路径写死；
3. 在保存前核对最终请求模板只含一个 scheme/authority，旧 host 为零次，动态 tool path 恰好一次，组合后
   除 `scheme://` 外不得再出现 `//`；若出现两个 scheme、两个 host、重复 path 或 host/path 双斜杠，立即
   停止，不做真实调用；
4. 等待草稿自动保存，再按受控流程重新发布；发布版本不得由“草稿已保存”推断；
5. 验证结束先撤销临时 URL/tunnel，再停止 ingress，并确认默认离线。

领导卡片主区按“公开结论 → 结果依据 → 边界说明”展示。`结果依据` 只能由授权 PostgreSQL
`BaseTierResultV1` 的主体、AG23 基础档位类型与 available 轮次数确定性生成；无授权结果或失败态不显示。
完整 resultRef、Trace、Request 保留在低显著性的“技术追踪信息”中，确保复制、审计与排障能力不变，
不得删改其持久化、绑定或幂等语义。

## Round 8J Windows E2E 进程树清理与 tunnel 证据边界

Windows 上的 `run-message-e2e` 是两层前台监督：outer inner 与内层 Feishu worker/formal dispatcher 都必须
进入精确 owned tree。Windows 启动器先创建启用 kill-on-close 的 Job Object，再启动一个尚不能 spawn 目标
命令的固定 gate；gate 加入 Job 后才被放行。因此包装根先退出也不会丢失后代 ownership，清理必须调用 Job
终止并确认 `ActiveProcesses=0`。POSIX 使用独立 session/process group，并在 leader 已退出时继续按 PGID
终止和探测。禁止使用进程名搜索或全局 Python/uv 清理；任何树级清理无法证明完成时，公开结果必须为失败。

2026-08-13 的受控复测曾在 INCONCLUSIVE/Ctrl+C 后遗留三组 worker/dispatcher Python 后代；人工按精确
进程清理后为零。修复后的离线 Windows 回归同时启动 owned 子树和独立无关进程，证明前者被回收、后者继续
存活。独立 Review 随后进一步复现“根已退出、后代仍存活”时初始 `81a50c3` 会误报成功；Job ownership
修复后的跨平台回归覆盖该竞态，非 Job 的已退出 Windows 根固定 fail closed。真实 supervisor 仍须在独立
Review 后重新验证，不得沿用修复前的进程状态作为通过证据。

本轮复测只证明 direct/group 原生 @ 入站、formal Command、初始检索卡与失败卡可达。最新 Dify 调用在 0 秒
失败，Job 被安全栅栏为 `DIFY_DISPATCH_OUTCOME_UNKNOWN`、attempt=1、turn=`dispatching`，禁止二次
POST；新版最终绿卡尚未由这一次真实复测证明。结束后 worker、dispatcher、8040 ingress、cloudflared、
tunnel state 均已清零，message profile 已 rollback。

本地临时 tunnel verifier 只证明 operator 主机到入口的可达性，不能证明企业 Dify 执行节点到入口的可达性。
在没有企业侧受控关联接收事实时，不得从本地通过结果猜测 DNS、企业出口、隧道路由或请求阶段，也不得新增
看似更精确的本地成功码。当前唯一安全结论仍是 outcome unknown；后续真实门禁必须分别核对企业 Dify 到入口、
formal 终态和新版 final card。

## Round 8K 真实成功闭环与停止判定

后续受控重测已经关闭 Round 8J 的业务门禁：临时 Tool ingress 从唯一 active public-S1 映射启动，本机
tunnel boundary verifier 通过；Dify node20 只在确认一个新 scheme/authority 与动态 `tool_path` 恰好一次后
保存并发布。内部群原生明确 @ 的自然语言 AG23 请求 accepted，先显示“正在检索”，随后同一张卡片更新为
绿色成功结果。权威结果为 CN5C、AG23 基础档位、两个有效轮次且两轮 100/100；主业务区显示自然语言
“结果依据”，完整 ResultRef/Trace/Request 只保留在低显著性技术追踪区。该成功调用同时证明本轮企业
Dify 执行节点到临时入口可达；不应再沿用 Round 8J 的本地 verifier 限制描述为当前阻塞。

验证结束后必须执行 profile rollback、停止本地 ingress/cloudflared/runtime 并移除 live state。本轮实际
结果为 8040 listener、cloudflared、worker、dispatcher、supervisor 均为 0，live tunnel state 不存在。
`verify_ephemeral_dify_tunnel.py --expect-stopped` 的判定边界如下：

- `httpx.TimeoutException` 或 `NetworkError` 保持既有语义：当次无法到达，判定 stopped；
- HTTP 响应只有同时满足状态码 530、`Server: cloudflare`、`Cache-Control` 含独立 `no-store` 指令、
  `Content-Type` 媒体类型为 `text/html` 时，才作为 Cloudflare edge 仍可达但 quick tunnel 无 origin 的 stopped
  证据；实现不得读取 response body；
- 401 可能来自真实 ingress，必须失败；其它状态、530 缺少或伪造任一必要元数据同样 fail closed。

因此严格 530 只能证明本地 origin/业务服务已撤销，不能表述为公网 URL 已不可达。若 edge 仍返回该失败
形态，文档只记录响应元数据类别，不记录 body、URL 或 token。

本轮 PTY Ctrl+C 没有传递给 supervisor，operator 使用已精确确认的 supervisor 根 PID 执行
`taskkill /T /F` 后证明零残留。这是受控应急回收证据，不是正常 `finally`/Ctrl+C 路径的真实验证；正常、
超时、异常、取消和根先退出的 owned-tree 清理由独立通过的 30 项离线进程树测试覆盖。禁止按进程名扩大
清理范围或把本次手工树级回收写成正常 supervisor 自清理。

## TASK-011C 固定 15 分钟领导演示入口

默认 `prepare-message-e2e` 仍固定生成 300 秒代次。领导演示只允许使用固定
`prepare-message-e2e-demo` 语义生成 900 秒代次；CLI 不接受任意 TTL。900 秒只写入新的 private live session
及其 message-evidence profile，FINALIZED onboarding predecessor 及其完整 hash 不变。精确 replay 不换 nonce、
不延长过期时间；rollback 从 session 中恢复原四个 challenge 字段（当前包括 300 秒），并再次证明完整
FINALIZED hash。

Tool ingress、quick tunnel 与企业 Dify node20 地址同步仍是一次性前置条件，不由飞书 launcher 创建或修改：

1. 先按正式 profile 启动 loopback Tool ingress 与受控 quick tunnel；
2. fixed formal profile 必须已通过既有 `harden-formal-profile`；node20 base URL 必须完整替换且不带尾斜杠，
   动态 `tool_path` 必须恰好带一个前导斜杠；组合结果除
   `scheme://` 外不得含 `//`；自动保存后按受控流程重新发布；
3. 先运行既有 tunnel boundary verifier。15 分钟 launcher 也会用固定 formal profile 静默重验该边界；失败
   只输出固定 FAILED，不启动 worker/dispatcher，不输出 URL 或 token。该 verifier 不能代替企业 Dify 发布
   与真实业务调用证据。

上述前置完成后，演示只运行一条前台命令：

```powershell
uv run --no-sync python scripts/run_feishu_message_e2e.py run-demo-15m
```

命令固定执行 boundary preflight → prepare-900 → 既有双 runtime supervisor → `finally` rollback。看到
`FEISHU_LIVE_MESSAGE_E2E_DEMO_READY` 后，operator 只在本机打开既有 private challenge 展示文件，在该前台
监督窗口内分别发送 direct 与内部群原生明确 @ challenge；challenge 不复制到聊天、日志或 Git。命令只输出
固定 READY 及最终 STOPPED/FAILED；PASS/INCONCLUSIVE 仍以被忽略的脱敏 evidence 和退出码区分。正常结束、
超时、异常或 Ctrl+C 都由既有 owned process tree 有界清理 worker/dispatcher，随后执行同一 rollback；任一
回滚证明失败时最终只能是 FAILED，禁止手改 profile。900 秒是 challenge 接收窗口；若到期时已有 formal Job
正在执行，仍只允许既有一次 120 秒有界排空，不能延长 challenge 或创建第二代。

本 follow-up 的离线实现不等于新的真实飞书/Dify 成功。历史 node20 双斜杠已由主 Review 在线修正并发布，
仓库只增加确定性回归，下一次真实演示仍由独立 Review 执行。

## PostgreSQL 迁移验证门禁

既定 TASK-003 测试 profile 同时含开发迁移变量和 `TEST_DATABASE_*`。禁止把该 profile 直接交给裸
`alembic current/check/upgrade/downgrade`：裸 Alembic 会读取开发迁移变量，不能证明目标是测试库。
TASK-011A 只允许以下专用入口完成测试库检查或结构往返：

```powershell
uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py check
uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py roundtrip
```

该入口把 `TEST_DATABASE_MIGRATION_URL/TEST_DATABASE_RUNTIME_ROLE` 显式映射给 Alembic，并在执行
任何 downgrade 前校验 URL 固定 host、实际 `current_database()`，以及
`host(inet_server_addr())` 为无掩码 IPv4 loopback。query 仅白名单零项或唯一一项当前运行时支持的 `sslmode`，
值限 `disable/prefer/require/verify-ca/verify-full`；`allow`、重复、空值、未知值及其他任何 key 均 fail closed，
fragment 始终拒绝，避免 `host/hostaddr/dbname/port/options/service` 等参数覆盖连接目标。缺字段、
非 PostgreSQL psycopg、非回环地址、库名或角色不匹配同样拒绝；输出只允许固定布尔值与 revision。
`roundtrip` 的固定路径为
`upgrade head -> downgrade 0006_task005c_run_status_task -> upgrade head`。恢复责任在调用 downgrade
之前生效；任何 downgrade 尝试后的异常或失败路径都会 best-effort `upgrade head`，但恢复成功不能把
原验证结果改成成功。
开发/生产迁移必须使用其各自单独批准的迁移 profile 和维护流程，不得借用这个测试入口。

`ws.Client.start()` 会阻塞到进程结束；SDK 负责自动重连。每进程只创建一个 client，配置连接总数必须为 `1..50`。多进程/集群连接按平台随机投递语义工作，不是广播，也不提供 exactly-once；`event_id/message_id` 与 card delivery 的 PostgreSQL 事实承担幂等。

运行日志只允许固定错误码以及既有脱敏 trace/request ID。SDK WS/REST 日志固定为 `ERROR`；禁止改为 `INFO` 或 `DEBUG`，因为这可能记录完整连接 URL、raw payload 或响应。回调正常完成预算为 3 秒；失败由平台按 15 秒、5 分钟、1 小时、6 小时重推，最多 4 次，PostgreSQL 幂等必须保持启用。

## 健康与失败

- `FEISHU_WORKER_DISABLED`：双门禁关闭，正常退出且不读取凭据、不构造 SDK。
- `FEISHU_CALLBACK_RETRY`：单次事件应由 SDK/平台重推；异常文本不含 payload 或凭据。
- `FEISHU_OUTBOUND_WORKER_FAILED`：数据库发现、投影或投递循环异常；supervisor 使独立进程失败退出，停止继续接收入站，避免静默停投递。
- outbound 轮询仅对明确 `retryable` 的 `RepositoryError` 使用固定小预算与有上限退避；任一成功 cycle 重置计数，
  stop/wake 立即打断退避。预算耗尽、非 retryable/未知异常与卡片投递错误继续 fail-fast。E2E supervisor 只通过固定
  子进程退出类别区分 `WS_*` 与 `OUTBOUND_*`，不读原始异常、业务值或 SDK raw 日志。
- `FEISHU_WORKER_EVENT_LOOP_POLICY_FAILED`：Windows worker 子进程未能在 runtime import 前安装 Selector policy；固定失败
  且不得构造 SDK、bridge 或数据库 engine。不得回退到 Proactor，也不得把该配置错误当成 transient retry。
- `FEISHU_WS_CLIENT_FAILED` / `FEISHU_WS_CLIENT_STOPPED`：长连接异常或意外返回；进程失败退出，由外部进程管理器按受控策略重启。

应用不得调用 SDK 私有 `_disconnect`。进程关闭与测试生命周期只能依赖操作系统进程停止或可注入 Fake lifecycle；自动重连仍由官方 SDK 管理。

## 停用与回滚

1. 停止独立 Feishu worker 进程；不要停止 Web/formal API。
2. 若只停出站，设置 `FEISHU_OUTBOUND_ENABLED=false` 后重新启动 worker；入站仍可持久化，恢复后只从 PostgreSQL 已提交事实继续，不重跑旧 Command/评分，也不会重复已有首卡绑定。
3. 若完全停用，设置 `FEISHU_WORKER_ENABLED=false`，或把 `APP_ENV` 移出 `feishu_worker`，然后保持进程停止/按禁用配置启动。
4. 必要时保持 worker=false、outbound=false，并以专用 `disable` mode 对同一精确 target 执行 mapping
   disable，使发现和投递查询 fail closed；mismatch 必须停止处理。不要删除或 rewire app/identity/chat，
   也不要删除 ingress、delivery、attempt、Conversation、Job 或公开事件事实。
5. 回退应用代码前保留 migration `0007/0008/0009/0010` 事实与审计；数据库 migration 的 downgrade 只能由单独批准的维护窗口执行。

恢复时先确认业务 tenant、app/identity/group mapping 均为 active，再恢复进程。初始发送在平台一小时 UUID 幂等窗口外若结果未知会保持可审计终态，必须人工核对，禁止直接自动重发。

## 领导演示清单

没有 `.env.task011a.local` 时固定记录 `FEISHU_PROFILE_NOT_PROVISIONED`，不得搜索其他 profile、构造
WS/REST client 或把 Fake 结果冒充真实飞书。离线演示先用可注入 Fake 重复执行以下矩阵：

1. 单聊与同租户内部群明确 `@` 共用公开投影，未 `@`、bot、跨租户与停用 binding 均不创建/投递；
2. 知识成功卡展示授权答案、受控引用、limitations 与脱敏 trace/request，失败和无公开结果不显示成功绿色；
3. AG23 唯一授权候选展示既有基础档位，零/多候选展示澄清，伪造 UUID 不绑定也不驱动评分；
4. queued 到 final 单调更新，重复/乱序、进程重启和平台成功后落库前崩溃不产生第二张首卡；
5. 超过一小时幂等窗口、重试上限、4xx/5xx/限流和人工 replay 均进入规定的可审计边界；
6. 停用/恢复 worker 后复用既有 ingress/command/delivery，Web/formal 默认路径继续通过。

截至第 6B 轮，Review 仅以 `Test-Path` 与 `git check-ignore` 确认精确 `.env.task011a.local` 不存在且路径
已被 ignore，没有读取文件或搜索其它 profile。Review 随后实际执行：

```powershell
uv run --no-sync python scripts/run_feishu_live_verify.py preflight
```

该命令固定输出 `FEISHU_PROFILE_NOT_PROVISIONED`、退出码 `1`，符合 fail closed；未构造 SDK/HTTP/WS
client，也未访问数据库或外部网络。

7B-2/7B-3 完成并通过独立 Review 后，真实联调只允许以下唯一顺序：

1. 用户只在本机 ignored `.env.task011a.local` 自行填入 App ID/Secret，不得发送到聊天、日志或仓库；
2. 先执行唯一首次读取门禁 `profile-harden`，确认固定 profile 的 protected DACL 已收紧并复检；
3. `discovery-prepare` 生成本地短期 challenge；
4. 启动 `discovery-capture`，用户现场发送单聊 challenge 与内部群明确 `@机器人` challenge；
5. `onboarding-finalize` 受控导入 DB 三字段、派生后的 `DB_SSL_MODE` 并唯一解析内部 S1 身份；
6. 仅对缺少 SSL 同步的历史 FINALIZED generation 运行 `onboarding-reconcile-db-ssl`；新 finalize 跳过；
7. `provision`；
8. 固定 `prepare-preflight` phase transition；
9. `preflight`；
10. 固定 `prepare-connection-smoke` phase transition；
11. 保持 `FEISHU_OUTBOUND_ENABLED=false` 执行限时 `connection-smoke`；
12. 受控启用独立 worker 与 outbound；
13. 使用不同于 discovery 的新 nonce，在专用单聊和内部群明确 `@机器人` 各发送一个 live challenge；
14. `message-evidence`；
15. 按“停用与回滚”停止 worker、关闭 outbound，并在需要时精确 `disable` mapping，保留事实与审计。

不得跳步或交换次序。没有专用消息时只记录 `INCONCLUSIVE` 并等待人工触发，禁止猜测
chat/message/open ID。证据只保存计数、状态、revision 和 SHA-256，不保存正文、原始 ID、raw response
或凭据；不得把平台发布状态、Fake 回归或进程存活冒充真实 E2E。

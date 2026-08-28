# PostgreSQL migrations

TASK-003 owns the first PostgreSQL 16 schema revision; TASK-004 adds only the indexed public
Conversation event replay path; TASK-005B adds the bounded approved scoring slice; TASK-005C adds
the formal Dify turn correlation boundary; TASK-011A adds the offline Feishu inbound identity and
idempotency facts. Migrations are explicit operator actions;
application import and startup never run Alembic or `metadata.create_all()`.

The database URL is provided only through `DB_MIGRATION_URL`; `DB_RUNTIME_ROLE` names the
non-owner role that receives DML privileges. Integration tests explicitly map the corresponding
`TEST_DATABASE_*` variables into those two names. `alembic.ini` intentionally contains no URL or
credentials.

测试 profile 同时含开发库与 `TEST_DATABASE_*` 变量，不得用它执行裸 Alembic downgrade。
TASK-011A 的测试库检查和往返只允许使用会硬校验回环专用库的入口：

```powershell
uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py check
uv run --env-file <original-checkout>/.env.task003.local python scripts/verify_task011a_migrations.py roundtrip
```

The initial revision creates only the M0 identity, conversation, job, and transactional-outbox
tables. Revision `0002_task004_public_event_replay` adds no table or business fact; it adds the
stable tenant/conversation/time/id replay index used by the formal SSE endpoint. Revision
`0003_task005b_scoring_slice` adds five immutable scoring source/rule/measurement/result/Evidence
tables for the explicitly approved AG23 base-tier slice; it does not create TestRun, review or
report facts and does not authorize any other workbook formula. Revision
`0004_task005b_scoring_hardening` keeps the applied 0003 history immutable, enforces the strict
publication/executable matrix, and extends reverse scope-clearance protection to scoring sources
and results; downgrade restores the exact 0003 constraint and trigger semantics.
Revision `0005_task005c_dify_turn_binding` records only bounded identifiers needed to correlate a
local Conversation turn with Dify task/conversation/message IDs and a validated business result.
It never stores prompts, Provider raw output, retrieved content, credentials, or free-form node
outputs. Database triggers enforce the same tenant, owner, permission-scope and classification
boundary as the parent Conversation in both write directions. A turn must be inserted as an empty
`pending` record, may transition only through `dispatching` to `completed` or `failed`, and cannot
leave a terminal state. Result and Provider bindings are immutable once written; non-completed
turns cannot pre-bind Provider identifiers. Matching Job and Message rows are locked and validated
at the database boundary, while reverse triggers reject later parent updates that would invalidate
an existing turn. A Provider message ID is unique per tenant, and a Provider conversation may be
reused only by later turns of the same local Conversation and owner.

Revision `0006_task005c_run_status_task` keeps 0005 immutable, adds an auditable reference from a
formal Dify turn to an existing PostgreSQL Job for `run_status`, and requires every completed
formal turn to bind a non-empty Provider task ID. The target Job is locked and must belong to the
same tenant, owner, and Conversation; reverse protection prevents its command payload from later
drifting. Provider task IDs are unique per tenant. Legacy non-formal adapters retain their earlier
optional task-ID compatibility because the new database constraint applies only to formal turns.

Revision `0007_task011a_feishu_inbound` adds the server-owned Feishu app, identity, and internal
group allowlists plus the redacted inbound audit fact. Transport `event_id` and business
`message_id` are independently unique; accepted rows bind the existing tenant Conversation and
Job in the same transaction. Runtime access is read-only for authoritative mapping tables and
select/insert/update for the ingress fact; DELETE is not granted. Neither raw message content nor
SDK credentials are stored in the ingress audit table. The revision does not add webhook
verification, a second conversation store, scoring rules, card sending, or external network access.
Its downgrade intentionally drops every created index without `if_exists`, so any applied-revision
drift fails visibly during the required upgrade/downgrade/upgrade verification.

Revision `0008_task011a_feishu_outbound` adds the durable public-card delivery and append-only
attempt facts. Revision `0009_task011a_delivery_app_idx` leaves the applied 0008 history
unchanged and adds only the child-side `(tenant_id, app_id)` foreign-key lookup index; it neither
broadens runtime grants nor changes card state.

Revision `0010_task011a_public_s1_audience` adds an explicit, default-`mapped_only` app audience.
Only `tenant_s1_public` binds a same-tenant public user and permission scope, enforced by composite
foreign keys and a nullability matrix. Existing app rows remain mapped-only. Accepted ingress rows
gain a constrained `principal_source` audit value; rejected, ignored, and unprocessed rows cannot
claim a principal source. The revision does not alter runtime grants or create any user, role,
scope, identity, score, or report fact. Downgrade removes the new provenance and maps the new
authorization-specific rejection back to the prior `unknown_identity` code before restoring the
0009 check constraint, so retained audit rows remain valid on the older schema.

The destructive verification command refuses every database except the explicitly configured
loopback `imaging_business_test` target:

```powershell
uv run --env-file .env.task003.local python scripts/verify_task004_migrations.py
```

The revision uses the database-level `btree_gist` extension for non-overlapping effective grants.
Because that extension may be shared or pre-provisioned by a DBA, downgrade removes only the
`imaging_business` schema objects and deliberately preserves the extension.

# TASK-MYSQL8-PHASE3E — Dify turn/binding MySQL PoC

## Contract

- Goal: prove a MySQL-only, EXECUTE-only write boundary for the formal Dify turn
  lifecycle without changing the PostgreSQL implementation or deploying it.
- Scope: pending → dispatching → completed/failed; provider-conversation ownership;
  provider-message uniqueness; immutable turn identity; active-scope clearance; and
  direct-DML rejection.
- Non-scope: Dify gateway/network calls, full repository routing, Feishu, company
  MySQL, and migration of PostgreSQL parent-message/job triggers.
- Rollback: do not enable this isolated lineage outside the local PoC database.

## MySQL model

`imaging_ai_phase3_dify_turns` is written only by four `SQL SECURITY DEFINER`
procedures: create, dispatch, complete, and fail. The runtime account receives
`SELECT` and `EXECUTE`, but no table DML. Trigger gates reject direct DML even for
a privileged accidental path unless the procedure session marker is present.

`imaging_ai_phase3_dify_provider_guards` is keyed by
`(tenant_id, provider_conversation_id)`. Completion locks that guard before the
turn row, records the first owner/conversation tuple, and rejects a different tuple.
The turn table additionally keeps the nullable unique
`(tenant_id, provider_message_id)` final backstop. Scope guard then provider guard
then turn is the declared lock order for the completion path.

## Evidence

- Local MySQL 8.0: `tests/mysql_poc/test_phase3e_dify_turns.py` covers legal and
  illegal state paths, direct DML, concurrent provider-conversation binding,
  duplicate turn idempotency key, and rollback.
- PostgreSQL: selected real database constraints in
  `tests/database/test_dify_formal_turn_binding.py` cover provider collision,
  parent drift, empty pending state, and parent/job/message immutability.

## Known boundary

This is intentionally not a full Dify repository migration. The actual PostgreSQL
parent tables (`conversations`, `conversation_messages`, `jobs`, and
`scoring_results`) remain enforced by their PostgreSQL triggers. The MySQL PoC
freezes their IDs in a Dify turn and blocks all direct turn mutation; porting the
cross-table parent-row validation is a subsequent Dify implementation slice.

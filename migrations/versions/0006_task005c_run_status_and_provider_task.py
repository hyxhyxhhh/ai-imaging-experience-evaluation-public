"""Add auditable run-status bindings and require formal Provider task IDs.

Revision ID: 0006_task005c_run_status_task
Revises: 0005_task005c_dify_turn_binding
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0006_task005c_run_status_task"
down_revision: str | None = "0005_task005c_dify_turn_binding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def upgrade() -> None:
    op.create_unique_constraint(
        op.f("uq_jobs_tenant_id_id"),
        "jobs",
        ["tenant_id", "id"],
        schema=SCHEMA,
    )
    op.add_column(
        "dify_orchestration_turns",
        sa.Column("run_status_job_id", postgresql.UUID(as_uuid=True)),
        schema=SCHEMA,
    )
    op.add_column(
        "dify_orchestration_turns",
        sa.Column(
            "provider_task_id_missing_legacy",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    # Revision 0005 allowed completed rows without a Provider task ID. Preserve
    # that truthful historical absence with an explicit audit marker; never
    # synthesize a Provider identifier. The old terminal-state trigger must be
    # suspended only for this deterministic, transactional backfill.
    op.execute(
        sa.text(
            f"ALTER TABLE {SCHEMA}.dify_orchestration_turns "
            "DISABLE TRIGGER trg_dify_turns_state_machine"
        )
    )
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.dify_orchestration_turns "
            "SET provider_task_id_missing_legacy = true "
            "WHERE status = 'completed' AND provider_task_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {SCHEMA}.dify_orchestration_turns "
            "ENABLE TRIGGER trg_dify_turns_state_machine"
        )
    )
    op.create_foreign_key(
        op.f("fk_dify_turns_tenant_run_status_job"),
        "dify_orchestration_turns",
        "jobs",
        ["tenant_id", "run_status_job_id"],
        ["tenant_id", "id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_dify_turns_run_status_job",
        "dify_orchestration_turns",
        ["tenant_id", "run_status_job_id"],
        schema=SCHEMA,
    )
    op.drop_constraint(
        op.f("ck_dify_orchestration_turns_result_binding_complete"),
        "dify_orchestration_turns",
        type_="check",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "result_binding_complete",
        "dify_orchestration_turns",
        "(result_id IS NULL AND run_status_job_id IS NULL AND source_capability IS NULL "
        "AND query_intent IS NULL) OR ((result_id IS NOT NULL) <> "
        "(run_status_job_id IS NOT NULL) AND source_capability IS NOT NULL "
        "AND query_intent IS NOT NULL)",
        schema=SCHEMA,
    )
    op.drop_constraint(
        op.f("ck_dify_orchestration_turns_completed_provider_binding"),
        "dify_orchestration_turns",
        type_="check",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "completed_provider_binding",
        "dify_orchestration_turns",
        "(status = 'completed' AND provider_conversation_id IS NOT NULL "
        "AND provider_message_id IS NOT NULL AND ((provider_task_id IS NOT NULL "
        "AND provider_task_id_missing_legacy = false) OR (provider_task_id IS NULL "
        "AND provider_task_id_missing_legacy = true))) OR "
        "(status <> 'completed' AND provider_conversation_id IS NULL "
        "AND provider_message_id IS NULL AND provider_task_id IS NULL "
        "AND provider_task_id_missing_legacy = false)",
        schema=SCHEMA,
    )
    op.create_index(
        "uq_dify_turns_tenant_provider_task",
        "dify_orchestration_turns",
        ["tenant_id", "provider_task_id"],
        unique=True,
        postgresql_where=sa.text("provider_task_id IS NOT NULL"),
        schema=SCHEMA,
    )
    _install_state_machine(include_run_status=True)
    _install_run_status_binding()
    _install_parent_protection(include_run_status=True)


def downgrade() -> None:
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f'DROP TRIGGER IF EXISTS trg_dify_turns_run_status_binding '
            f'ON {SCHEMA}.dify_orchestration_turns'
        )
    )
    op.execute(
        sa.text(f"DROP FUNCTION IF EXISTS {SCHEMA}.enforce_dify_turn_run_status_binding()")
    )
    _install_state_machine(include_run_status=False)
    _install_parent_protection(include_run_status=False)
    op.drop_index(
        "uq_dify_turns_tenant_provider_task",
        table_name="dify_orchestration_turns",
        schema=SCHEMA,
    )
    op.drop_constraint(
        op.f("ck_dify_orchestration_turns_completed_provider_binding"),
        "dify_orchestration_turns",
        type_="check",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "completed_provider_binding",
        "dify_orchestration_turns",
        "(status = 'completed' AND provider_conversation_id IS NOT NULL "
        "AND provider_message_id IS NOT NULL) OR "
        "(status <> 'completed' AND provider_conversation_id IS NULL "
        "AND provider_message_id IS NULL AND provider_task_id IS NULL)",
        schema=SCHEMA,
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {SCHEMA}.dify_orchestration_turns "
            "DROP COLUMN IF EXISTS provider_task_id_missing_legacy"
        )
    )
    op.drop_constraint(
        op.f("ck_dify_orchestration_turns_result_binding_complete"),
        "dify_orchestration_turns",
        type_="check",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "result_binding_complete",
        "dify_orchestration_turns",
        "(result_id IS NULL AND source_capability IS NULL AND query_intent IS NULL) OR "
        "(result_id IS NOT NULL AND source_capability IS NOT NULL "
        "AND query_intent IS NOT NULL)",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_dify_turns_run_status_job",
        table_name="dify_orchestration_turns",
        schema=SCHEMA,
    )
    op.drop_constraint(
        op.f("fk_dify_turns_tenant_run_status_job"),
        "dify_orchestration_turns",
        type_="foreignkey",
        schema=SCHEMA,
    )
    op.drop_column("dify_orchestration_turns", "run_status_job_id", schema=SCHEMA)
    op.drop_constraint(
        op.f("uq_jobs_tenant_id_id"),
        "jobs",
        type_="unique",
        schema=SCHEMA,
    )
    for function in (
        "enforce_dify_turn_state_machine",
        "protect_dify_turn_parent_bindings",
    ):
        op.execute(sa.text(f"REVOKE ALL ON FUNCTION {SCHEMA}.{function}() FROM PUBLIC"))
        op.execute(
            sa.text(f'GRANT EXECUTE ON FUNCTION {SCHEMA}.{function}() TO "{runtime_role}"')
        )


def _install_state_machine(*, include_run_status: bool) -> None:
    run_initial = " OR NEW.run_status_job_id IS NOT NULL" if include_run_status else ""
    legacy_initial = " OR NEW.provider_task_id_missing_legacy" if include_run_status else ""
    legacy_identity_old = (
        ", OLD.provider_task_id_missing_legacy" if include_run_status else ""
    )
    legacy_identity_new = (
        ", NEW.provider_task_id_missing_legacy" if include_run_status else ""
    )
    old_binding = (
        "OLD.result_id IS NOT NULL OR OLD.run_status_job_id IS NOT NULL"
        if include_run_status
        else "OLD.result_id IS NOT NULL"
    )
    old_tuple = (
        "OLD.result_id, OLD.run_status_job_id, OLD.source_capability, OLD.query_intent"
        if include_run_status
        else "OLD.result_id, OLD.source_capability, OLD.query_intent"
    )
    new_tuple = (
        "NEW.result_id, NEW.run_status_job_id, NEW.source_capability, NEW.query_intent"
        if include_run_status
        else "NEW.result_id, NEW.source_capability, NEW.query_intent"
    )
    op.execute(
        sa.text(
            f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.enforce_dify_turn_state_machine()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    IF NEW.status <> 'pending'
                       OR NEW.result_id IS NOT NULL{run_initial}
                       OR NEW.source_capability IS NOT NULL
                       OR NEW.query_intent IS NOT NULL
                       OR NEW.provider_conversation_id IS NOT NULL
                       OR NEW.provider_message_id IS NOT NULL
                       OR NEW.provider_task_id IS NOT NULL{legacy_initial} THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'Dify turn must start as an empty pending binding',
                            CONSTRAINT = 'dify_turn_initial_state_valid';
                    END IF;
                    RETURN NEW;
                END IF;
                IF (OLD.tenant_id, OLD.owner_user_id, OLD.permission_scope_id,
                    OLD.conversation_id, OLD.user_message_id, OLD.assistant_message_id,
                    OLD.turn_ref, OLD.conversation_ref, OLD.classification{legacy_identity_old})
                   IS DISTINCT FROM
                   (NEW.tenant_id, NEW.owner_user_id, NEW.permission_scope_id,
                    NEW.conversation_id, NEW.user_message_id, NEW.assistant_message_id,
                    NEW.turn_ref, NEW.conversation_ref,
                    NEW.classification{legacy_identity_new}) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify turn identity is immutable',
                        CONSTRAINT = 'dify_turn_identity_immutable';
                END IF;
                IF OLD.status IN ('completed', 'failed') THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify turn terminal state is immutable',
                        CONSTRAINT = 'dify_turn_terminal_immutable';
                ELSIF OLD.status = 'pending' AND NEW.status <> 'dispatching' THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify turn transition is invalid',
                        CONSTRAINT = 'dify_turn_transition_allowed';
                ELSIF OLD.status = 'dispatching'
                   AND NEW.status NOT IN ('dispatching', 'completed', 'failed') THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify turn transition is invalid',
                        CONSTRAINT = 'dify_turn_transition_allowed';
                END IF;
                IF OLD.status = 'pending'
                   AND (NEW.result_id IS NOT NULL{run_initial}
                        OR NEW.source_capability IS NOT NULL
                        OR NEW.query_intent IS NOT NULL
                        OR NEW.provider_conversation_id IS NOT NULL
                        OR NEW.provider_message_id IS NOT NULL
                        OR NEW.provider_task_id IS NOT NULL) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify dispatch cannot pre-bind facts',
                        CONSTRAINT = 'dify_turn_dispatch_facts_empty';
                END IF;
                IF ({old_binding})
                   AND ({old_tuple}) IS DISTINCT FROM ({new_tuple}) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify turn result binding is immutable',
                        CONSTRAINT = 'dify_turn_result_binding_immutable';
                END IF;
                IF (OLD.provider_conversation_id IS NOT NULL
                    OR OLD.provider_message_id IS NOT NULL
                    OR OLD.provider_task_id IS NOT NULL)
                   AND (OLD.provider_conversation_id, OLD.provider_message_id,
                        OLD.provider_task_id)
                       IS DISTINCT FROM
                       (NEW.provider_conversation_id, NEW.provider_message_id,
                        NEW.provider_task_id) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify Provider binding is immutable',
                        CONSTRAINT = 'dify_turn_provider_binding_immutable';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )


def _install_run_status_binding() -> None:
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_dify_turn_run_status_binding()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            DECLARE
                target_payload jsonb;
            BEGIN
                IF NEW.run_status_job_id IS NULL THEN
                    RETURN NEW;
                END IF;
                IF NEW.source_capability IS DISTINCT FROM 'context_read'
                   OR NEW.query_intent IS DISTINCT FROM 'run_status'
                   OR NEW.result_id IS NOT NULL THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'run status result binding is invalid',
                        CONSTRAINT = 'dify_turn_run_status_kind_enforced';
                END IF;
                SELECT job.payload_json INTO target_payload
                  FROM {SCHEMA}.jobs AS job
                 WHERE job.tenant_id = NEW.tenant_id
                   AND job.id = NEW.run_status_job_id
                 FOR SHARE;
                IF NOT FOUND
                   OR target_payload->>'ownerUserId' IS DISTINCT FROM NEW.owner_user_id::text
                   OR target_payload->>'conversationId'
                      IS DISTINCT FROM NEW.conversation_id::text THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'run status job is outside the Dify turn boundary',
                        CONSTRAINT = 'dify_turn_run_status_job_enforced';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_turns_run_status_binding "
            f"BEFORE INSERT OR UPDATE OF tenant_id, owner_user_id, conversation_id, "
            f"result_id, run_status_job_id, source_capability, query_intent "
            f"ON {SCHEMA}.dify_orchestration_turns FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.enforce_dify_turn_run_status_binding()"
        )
    )
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f"REVOKE ALL ON FUNCTION "
            f"{SCHEMA}.enforce_dify_turn_run_status_binding() FROM PUBLIC"
        )
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION "
            f'{SCHEMA}.enforce_dify_turn_run_status_binding() TO "{runtime_role}"'
        )
    )


def _install_parent_protection(*, include_run_status: bool) -> None:
    target_delete = (
        " OR turn.run_status_job_id = OLD.id" if include_run_status else ""
    )
    target_update = (
        f"""
                    ELSIF EXISTS (
                        SELECT 1 FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND turn.run_status_job_id = OLD.id
                    ) AND (OLD.tenant_id, OLD.id, OLD.payload_json)
                           IS DISTINCT FROM
                           (NEW.tenant_id, NEW.id, NEW.payload_json) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'job is bound as an auditable run status result',
                            CONSTRAINT = 'dify_turn_run_status_parent_immutable';
        """
        if include_run_status
        else ""
    )
    op.execute(
        sa.text(
            f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            BEGIN
                IF TG_TABLE_NAME = 'conversation_messages' THEN
                    IF EXISTS (
                        SELECT 1 FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND (turn.user_message_id = OLD.id OR turn.assistant_message_id = OLD.id)
                    ) AND TG_OP = 'DELETE' THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'message is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_message_parent_immutable';
                    ELSIF EXISTS (
                        SELECT 1 FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND (turn.user_message_id = OLD.id OR turn.assistant_message_id = OLD.id)
                    ) AND (OLD.tenant_id, OLD.id, OLD.conversation_id, OLD.role,
                            OLD.message_type, OLD.content_json, OLD.status,
                            OLD.classification, OLD.permission_scope_id, OLD.correlation_id)
                           IS DISTINCT FROM
                           (NEW.tenant_id, NEW.id, NEW.conversation_id, NEW.role,
                            NEW.message_type, NEW.content_json, NEW.status,
                            NEW.classification, NEW.permission_scope_id, NEW.correlation_id) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'message is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_message_parent_immutable';
                    END IF;
                ELSIF TG_TABLE_NAME = 'jobs' THEN
                    IF EXISTS (
                        SELECT 1 FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND (turn.id = OLD.id{target_delete})
                    ) AND TG_OP = 'DELETE' THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'job is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_job_parent_immutable';
                    ELSIF EXISTS (
                        SELECT 1 FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id AND turn.id = OLD.id
                    ) AND (OLD.tenant_id, OLD.id, OLD.job_type, OLD.payload_json)
                           IS DISTINCT FROM
                           (NEW.tenant_id, NEW.id, NEW.job_type, NEW.payload_json) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'job command is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_job_parent_immutable';
                    {target_update}
                    END IF;
                END IF;
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )


def _runtime_role() -> str:
    value = context.config.attributes.get("runtime_role")
    if not isinstance(value, str) or not _ROLE_PATTERN.fullmatch(value):
        raise RuntimeError("validated runtime_role is required")
    return value

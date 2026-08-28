"""Persist formal Dify turn, Provider, and deterministic result associations.

Revision ID: 0005_task005c_dify_turn_binding
Revises: 0004_task005b_scoring_hardening
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0005_task005c_dify_turn_binding"
down_revision: str | None = "0004_task005b_scoring_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def upgrade() -> None:
    op.create_table(
        "dify_orchestration_turns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_scope_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assistant_message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("turn_ref", sa.String(128), nullable=False),
        sa.Column("conversation_ref", sa.String(42), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("source_capability", sa.String(40)),
        sa.Column("query_intent", sa.String(40)),
        sa.Column("result_id", postgresql.UUID(as_uuid=True)),
        sa.Column("provider_conversation_id", sa.String(128)),
        sa.Column("provider_message_id", sa.String(128)),
        sa.Column("provider_task_id", sa.String(128)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            [f"{SCHEMA}.users.tenant_id", f"{SCHEMA}.users.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_owner",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [f"{SCHEMA}.permission_scopes.tenant_id", f"{SCHEMA}.permission_scopes.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_scope",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_conversation",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            [f"{SCHEMA}.scoring_results.tenant_id", f"{SCHEMA}.scoring_results.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_result",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_dify_turns_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "turn_ref", name="uq_dify_turns_tenant_turn_ref"),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="classification_allowed"
        ),
        sa.CheckConstraint(
            "status IN ('pending','dispatching','completed','failed')",
            name="status_allowed",
        ),
        sa.CheckConstraint(
            "(result_id IS NULL AND source_capability IS NULL AND query_intent IS NULL) OR "
            "(result_id IS NOT NULL AND source_capability IS NOT NULL "
            "AND query_intent IS NOT NULL)",
            name="result_binding_complete",
        ),
        sa.CheckConstraint(
            "(status = 'completed' AND provider_conversation_id IS NOT NULL "
            "AND provider_message_id IS NOT NULL) OR "
            "(status <> 'completed' AND provider_conversation_id IS NULL "
            "AND provider_message_id IS NULL AND provider_task_id IS NULL)",
            name="completed_provider_binding",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dify_turns_owner",
        "dify_orchestration_turns",
        ["tenant_id", "owner_user_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dify_turns_scope",
        "dify_orchestration_turns",
        ["tenant_id", "permission_scope_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dify_turns_conversation",
        "dify_orchestration_turns",
        ["tenant_id", "conversation_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dify_turns_result",
        "dify_orchestration_turns",
        ["tenant_id", "result_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dify_turns_provider_conversation",
        "dify_orchestration_turns",
        ["tenant_id", "provider_conversation_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "uq_dify_turns_tenant_provider_message",
        "dify_orchestration_turns",
        ["tenant_id", "provider_message_id"],
        unique=True,
        postgresql_where=sa.text("provider_message_id IS NOT NULL"),
        schema=SCHEMA,
    )
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_dify_provider_conversation_boundary()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            BEGIN
                IF NEW.provider_conversation_id IS NULL THEN
                    RETURN NEW;
                END IF;
                PERFORM pg_catalog.pg_advisory_xact_lock(
                    pg_catalog.hashtextextended(
                        NEW.tenant_id::text || ':' || NEW.provider_conversation_id,
                        0
                    )
                );
                IF EXISTS (
                    SELECT 1
                      FROM {SCHEMA}.dify_orchestration_turns AS prior
                     WHERE prior.tenant_id = NEW.tenant_id
                       AND prior.provider_conversation_id = NEW.provider_conversation_id
                       AND prior.id <> NEW.id
                       AND (prior.owner_user_id IS DISTINCT FROM NEW.owner_user_id
                            OR prior.conversation_id IS DISTINCT FROM NEW.conversation_id
                            OR prior.conversation_ref IS DISTINCT FROM NEW.conversation_ref)
                ) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Provider conversation belongs to another local conversation',
                        CONSTRAINT = 'dify_provider_conversation_boundary_enforced';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_dify_turn_conversation_boundary()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            DECLARE
                parent_owner uuid;
                parent_scope uuid;
                parent_classification text;
            BEGIN
                IF TG_TABLE_NAME = 'dify_orchestration_turns' THEN
                    SELECT owner_user_id, permission_scope_id, classification
                      INTO parent_owner, parent_scope, parent_classification
                      FROM {SCHEMA}.conversations
                     WHERE tenant_id = NEW.tenant_id
                       AND id = NEW.conversation_id
                     FOR SHARE;
                    IF parent_owner IS NULL
                       OR parent_owner IS DISTINCT FROM NEW.owner_user_id
                       OR parent_scope IS DISTINCT FROM NEW.permission_scope_id
                       OR parent_classification IS DISTINCT FROM NEW.classification THEN
                        RAISE EXCEPTION USING
                            ERRCODE = '23514',
                            MESSAGE = 'Dify turn does not match its conversation boundary',
                            CONSTRAINT = 'dify_turn_conversation_boundary_enforced';
                    END IF;
                ELSIF TG_TABLE_NAME = 'conversations'
                   AND EXISTS (
                       SELECT 1
                         FROM {SCHEMA}.dify_orchestration_turns AS turn
                        WHERE turn.tenant_id = NEW.tenant_id
                          AND turn.conversation_id = NEW.id
                          AND (turn.owner_user_id IS DISTINCT FROM NEW.owner_user_id
                               OR turn.permission_scope_id IS DISTINCT FROM NEW.permission_scope_id
                               OR turn.classification IS DISTINCT FROM NEW.classification)
                   ) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'conversation update conflicts with an existing Dify turn',
                        CONSTRAINT = 'conversation_dify_turn_boundary_enforced';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_dify_turn_state_machine()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    IF NEW.status <> 'pending'
                       OR NEW.result_id IS NOT NULL
                       OR NEW.source_capability IS NOT NULL
                       OR NEW.query_intent IS NOT NULL
                       OR NEW.provider_conversation_id IS NOT NULL
                       OR NEW.provider_message_id IS NOT NULL
                       OR NEW.provider_task_id IS NOT NULL THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'Dify turn must start as an empty pending binding',
                            CONSTRAINT = 'dify_turn_initial_state_valid';
                    END IF;
                    RETURN NEW;
                END IF;
                IF (OLD.tenant_id, OLD.owner_user_id, OLD.permission_scope_id,
                    OLD.conversation_id, OLD.user_message_id, OLD.assistant_message_id,
                    OLD.turn_ref, OLD.conversation_ref, OLD.classification)
                   IS DISTINCT FROM
                   (NEW.tenant_id, NEW.owner_user_id, NEW.permission_scope_id,
                    NEW.conversation_id, NEW.user_message_id, NEW.assistant_message_id,
                    NEW.turn_ref, NEW.conversation_ref, NEW.classification) THEN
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
                   AND (NEW.result_id IS NOT NULL OR NEW.source_capability IS NOT NULL
                        OR NEW.query_intent IS NOT NULL
                        OR NEW.provider_conversation_id IS NOT NULL
                        OR NEW.provider_message_id IS NOT NULL
                        OR NEW.provider_task_id IS NOT NULL) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'Dify dispatch cannot pre-bind facts',
                        CONSTRAINT = 'dify_turn_dispatch_facts_empty';
                END IF;
                IF OLD.result_id IS NOT NULL
                   AND (OLD.result_id, OLD.source_capability, OLD.query_intent)
                       IS DISTINCT FROM
                       (NEW.result_id, NEW.source_capability, NEW.query_intent) THEN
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
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_dify_turn_message_binding()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            DECLARE
                command_job_type text;
                command_payload jsonb;
                message_conversation uuid;
                message_scope uuid;
                message_classification text;
                message_role text;
                message_type text;
                message_correlation text;
            BEGIN
                SELECT job.job_type, job.payload_json
                  INTO command_job_type, command_payload
                  FROM {SCHEMA}.jobs AS job
                 WHERE job.tenant_id = NEW.tenant_id
                   AND job.id = NEW.id
                 FOR SHARE;
                IF NOT FOUND
                   OR command_job_type IS DISTINCT FROM 'conversation.message.generate.v1'
                   OR command_payload->>'ownerUserId' IS DISTINCT FROM NEW.owner_user_id::text
                   OR command_payload->>'conversationId' IS DISTINCT FROM NEW.conversation_id::text
                   OR command_payload->>'userMessageId' IS DISTINCT FROM NEW.user_message_id::text
                   OR command_payload->>'assistantMessageId'
                      IS DISTINCT FROM NEW.assistant_message_id::text THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'Dify turn does not match its message command',
                        CONSTRAINT = 'dify_turn_job_binding_enforced';
                END IF;

                SELECT msg.conversation_id, msg.permission_scope_id, msg.classification,
                       msg.role, msg.message_type, msg.correlation_id
                  INTO message_conversation, message_scope, message_classification,
                       message_role, message_type, message_correlation
                  FROM {SCHEMA}.conversation_messages AS msg
                 WHERE msg.tenant_id = NEW.tenant_id
                   AND msg.id = NEW.user_message_id
                 FOR SHARE;
                IF NOT FOUND
                   OR message_conversation IS DISTINCT FROM NEW.conversation_id
                   OR message_scope IS DISTINCT FROM NEW.permission_scope_id
                   OR message_classification IS DISTINCT FROM NEW.classification
                   OR message_role IS DISTINCT FROM 'user'
                   OR message_type IS DISTINCT FROM 'user_text'
                   OR message_correlation IS DISTINCT FROM NEW.id::text THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'Dify turn user message binding is invalid',
                        CONSTRAINT = 'dify_turn_user_message_binding_enforced';
                END IF;

                IF NEW.status = 'completed' THEN
                    SELECT msg.conversation_id, msg.permission_scope_id, msg.classification,
                           msg.role, msg.message_type, msg.correlation_id
                      INTO message_conversation, message_scope, message_classification,
                           message_role, message_type, message_correlation
                      FROM {SCHEMA}.conversation_messages AS msg
                     WHERE msg.tenant_id = NEW.tenant_id
                       AND msg.id = NEW.assistant_message_id
                     FOR SHARE;
                    IF NOT FOUND
                       OR message_conversation IS DISTINCT FROM NEW.conversation_id
                       OR message_scope IS DISTINCT FROM NEW.permission_scope_id
                       OR message_classification IS DISTINCT FROM NEW.classification
                       OR message_role IS DISTINCT FROM 'assistant'
                       OR message_type IS DISTINCT FROM 'assistant_answer'
                       OR message_correlation IS DISTINCT FROM NEW.id::text THEN
                        RAISE EXCEPTION USING
                            ERRCODE = '23514',
                            MESSAGE = 'Dify turn assistant message binding is invalid',
                            CONSTRAINT = 'dify_turn_assistant_message_binding_enforced';
                    END IF;
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, {SCHEMA}
            AS $function$
            BEGIN
                IF TG_TABLE_NAME = 'conversation_messages' THEN
                    IF EXISTS (
                        SELECT 1
                          FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND (turn.user_message_id = OLD.id
                                OR turn.assistant_message_id = OLD.id)
                    ) AND TG_OP = 'DELETE' THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'message is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_message_parent_immutable';
                    ELSIF EXISTS (
                        SELECT 1
                          FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND (turn.user_message_id = OLD.id
                                OR turn.assistant_message_id = OLD.id)
                    ) AND (OLD.tenant_id, OLD.id, OLD.conversation_id, OLD.role,
                            OLD.message_type, OLD.content_json, OLD.status,
                            OLD.classification, OLD.permission_scope_id,
                            OLD.correlation_id)
                           IS DISTINCT FROM
                           (NEW.tenant_id, NEW.id, NEW.conversation_id, NEW.role,
                            NEW.message_type, NEW.content_json, NEW.status,
                            NEW.classification, NEW.permission_scope_id,
                            NEW.correlation_id) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'message is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_message_parent_immutable';
                    END IF;
                ELSIF TG_TABLE_NAME = 'jobs' THEN
                    IF EXISTS (
                        SELECT 1
                          FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND turn.id = OLD.id
                    ) AND TG_OP = 'DELETE' THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'job command is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_job_parent_immutable';
                    ELSIF EXISTS (
                        SELECT 1
                          FROM {SCHEMA}.dify_orchestration_turns AS turn
                         WHERE turn.tenant_id = OLD.tenant_id
                           AND turn.id = OLD.id
                    ) AND (OLD.tenant_id, OLD.id, OLD.job_type, OLD.payload_json)
                           IS DISTINCT FROM
                           (NEW.tenant_id, NEW.id, NEW.job_type, NEW.payload_json) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'job command is bound to an auditable Dify turn',
                            CONSTRAINT = 'dify_turn_job_parent_immutable';
                    END IF;
                END IF;
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_provider_conversation_boundary "
            f"BEFORE INSERT OR UPDATE OF tenant_id, owner_user_id, conversation_id, "
            f"conversation_ref, provider_conversation_id "
            f"ON {SCHEMA}.dify_orchestration_turns FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.enforce_dify_provider_conversation_boundary()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_turns_state_machine "
            f"BEFORE INSERT OR UPDATE ON {SCHEMA}.dify_orchestration_turns FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.enforce_dify_turn_state_machine()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_turns_scope_clearance "
            f"BEFORE INSERT OR UPDATE OF tenant_id, permission_scope_id, classification "
            f"ON {SCHEMA}.dify_orchestration_turns FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.enforce_resource_scope_clearance()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_turns_conversation_boundary "
            f"BEFORE INSERT OR UPDATE OF tenant_id, owner_user_id, permission_scope_id, "
            f"conversation_id, classification ON {SCHEMA}.dify_orchestration_turns "
            f"FOR EACH ROW EXECUTE FUNCTION "
            f"{SCHEMA}.enforce_dify_turn_conversation_boundary()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_dify_turns_message_binding "
            f"BEFORE INSERT OR UPDATE OF tenant_id, owner_user_id, permission_scope_id, "
            f"conversation_id, user_message_id, assistant_message_id, classification, status "
            f"ON {SCHEMA}.dify_orchestration_turns FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.enforce_dify_turn_message_binding()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_conversations_dify_turn_boundary "
            f"BEFORE UPDATE OF owner_user_id, permission_scope_id, classification "
            f"ON {SCHEMA}.conversations FOR EACH ROW EXECUTE FUNCTION "
            f"{SCHEMA}.enforce_dify_turn_conversation_boundary()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_conversation_messages_dify_turn_immutable "
            f"BEFORE UPDATE OR DELETE ON {SCHEMA}.conversation_messages FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings()"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_jobs_dify_turn_immutable "
            f"BEFORE UPDATE OR DELETE ON {SCHEMA}.jobs FOR EACH ROW "
            f"EXECUTE FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings()"
        )
    )
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f'GRANT SELECT, INSERT, UPDATE ON {SCHEMA}."dify_orchestration_turns" '
            f'TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"REVOKE ALL ON FUNCTION "
            f"{SCHEMA}.enforce_dify_provider_conversation_boundary() FROM PUBLIC"
        )
    )
    op.execute(
        sa.text(
            f"REVOKE ALL ON FUNCTION {SCHEMA}.enforce_dify_turn_conversation_boundary() FROM PUBLIC"
        )
    )
    op.execute(
        sa.text(f"REVOKE ALL ON FUNCTION {SCHEMA}.enforce_dify_turn_state_machine() FROM PUBLIC")
    )
    op.execute(
        sa.text(f"REVOKE ALL ON FUNCTION {SCHEMA}.enforce_dify_turn_message_binding() FROM PUBLIC")
    )
    op.execute(
        sa.text(f"REVOKE ALL ON FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings() FROM PUBLIC")
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION "
            f'{SCHEMA}.enforce_dify_provider_conversation_boundary() TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION "
            f'{SCHEMA}.enforce_dify_turn_conversation_boundary() TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION {SCHEMA}.enforce_dify_turn_state_machine() "
            f'TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION {SCHEMA}.enforce_dify_turn_message_binding() "
            f'TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"GRANT EXECUTE ON FUNCTION {SCHEMA}.protect_dify_turn_parent_bindings() "
            f'TO "{runtime_role}"'
        )
    )


def downgrade() -> None:
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f'REVOKE ALL PRIVILEGES ON {SCHEMA}."dify_orchestration_turns" FROM "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_jobs_dify_turn_immutable ON {SCHEMA}.jobs"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_conversation_messages_dify_turn_immutable "
            f"ON {SCHEMA}.conversation_messages"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_conversations_dify_turn_boundary ON {SCHEMA}.conversations"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_dify_turns_conversation_boundary "
            f"ON {SCHEMA}.dify_orchestration_turns"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_dify_turns_message_binding "
            f"ON {SCHEMA}.dify_orchestration_turns"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_dify_provider_conversation_boundary "
            f"ON {SCHEMA}.dify_orchestration_turns"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_dify_turns_state_machine "
            f"ON {SCHEMA}.dify_orchestration_turns"
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_dify_turns_scope_clearance "
            f"ON {SCHEMA}.dify_orchestration_turns"
        )
    )
    op.drop_table("dify_orchestration_turns", schema=SCHEMA)
    op.execute(
        sa.text(f"DROP FUNCTION IF EXISTS {SCHEMA}.enforce_dify_turn_conversation_boundary()")
    )
    op.execute(
        sa.text(
            f"DROP FUNCTION IF EXISTS {SCHEMA}.enforce_dify_provider_conversation_boundary()"
        )
    )
    op.execute(sa.text(f"DROP FUNCTION IF EXISTS {SCHEMA}.enforce_dify_turn_state_machine()"))
    op.execute(sa.text(f"DROP FUNCTION IF EXISTS {SCHEMA}.enforce_dify_turn_message_binding()"))
    op.execute(sa.text(f"DROP FUNCTION IF EXISTS {SCHEMA}.protect_dify_turn_parent_bindings()"))


def _runtime_role() -> str:
    value = context.config.attributes.get("runtime_role")
    if not isinstance(value, str) or not _ROLE_PATTERN.fullmatch(value):
        raise RuntimeError("validated runtime_role is required")
    return value

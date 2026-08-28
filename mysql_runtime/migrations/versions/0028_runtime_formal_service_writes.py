# ruff: noqa: E501
"""Controlled core writes required by the MySQL Formal Runtime service.

These procedures preserve the existing PostgreSQL Formal Service contract.
They are deliberately transaction-neutral: the caller owns commit/rollback so
conversation, job, Dify facts and outbox facts can remain one UoW.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0028_runtime_formal_uow"
down_revision: str | Sequence[str] | None = "0027_runtime_seed_cleanup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Formal service writes now use the active Python UoW transaction; no
    # trigger or stored-procedure privileges are required for this revision.
    return
    # PostgreSQL freezes a Dify-bound job's command identity only.  Lease,
    # attempt, status and fenced terminal updates must remain possible, or a
    # completed provider turn could leave the durable command permanently
    # running.  The earlier MySQL gate rejected every UPDATE, which was
    # stricter than (and incompatible with) the formal PostgreSQL contract.
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_jobs_dify_update"))
    op.execute(
        sa.text(
            """
            CREATE TRIGGER trg_imaging_ai_jobs_dify_update
            BEFORE UPDATE ON imaging_ai_jobs FOR EACH ROW
            BEGIN
              IF EXISTS(
                SELECT 1 FROM imaging_ai_dify_orchestration_turns
                 WHERE tenant_id=OLD.tenant_id AND id=OLD.id
              ) AND (
                NEW.tenant_id<>OLD.tenant_id OR NEW.id<>OLD.id
                OR NEW.job_type<>OLD.job_type
                OR NOT (NEW.payload_json <=> OLD.payload_json)
              ) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify bound job is immutable';
              END IF;
            END
            """
        )
    )
    for procedure in (
        "imaging_ai_create_conversation",
        "imaging_ai_rename_conversation",
        "imaging_ai_archive_conversation",
        "imaging_ai_claim_formal_job",
        "imaging_ai_expire_exhausted_formal_jobs",
        "imaging_ai_quarantine_unattributed_formal_jobs",
        "imaging_ai_finish_formal_job",
        "imaging_ai_finish_dispatch_outcome_unknown",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))

    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_create_conversation(
              IN p_id BINARY(16), IN p_tenant BINARY(16), IN p_owner BINARY(16),
              IN p_title VARCHAR(120), IN p_channel VARCHAR(20), IN p_classification VARCHAR(2),
              IN p_scope BINARY(16), IN p_created DATETIME(6)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              IF p_title='' OR p_channel NOT IN ('web','feishu','cli','mcp')
                 OR p_classification NOT IN ('S1','S2','S3','S4') THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid conversation';
              END IF;
              IF NOT EXISTS(
                SELECT 1 FROM imaging_ai_users u
                 JOIN imaging_ai_user_roles ur ON ur.tenant_id=u.tenant_id AND ur.user_id=u.id
                 JOIN imaging_ai_scopes s ON s.tenant_id=ur.tenant_id AND s.id=ur.permission_scope_id
                 WHERE u.tenant_id=p_tenant AND u.id=p_owner AND u.status='active'
                   AND ur.status='active' AND ur.valid_from<=UTC_TIMESTAMP(6)
                   AND (ur.valid_to IS NULL OR ur.valid_to>UTC_TIMESTAMP(6))
                   AND s.id=p_scope AND s.status='active' AND s.valid_from<=UTC_TIMESTAMP(6)
                   AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6))
                   AND FIELD(s.classification_clearance,'S1','S2','S3','S4')>=FIELD(p_classification,'S1','S2','S3','S4')
              ) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conversation parent boundary invalid';
              END IF;
              INSERT INTO imaging_ai_conversations(
                id,tenant_id,owner_user_id,title,status,source_channel,classification,
                permission_scope_id,row_version,created_at,updated_at
              ) VALUES(
                p_id,p_tenant,p_owner,p_title,'active',p_channel,p_classification,p_scope,
                0,p_created,p_created
              );
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_expire_exhausted_formal_jobs(
              IN p_tenant BINARY(16),IN p_job_type VARCHAR(120),IN p_owner BINARY(16)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6); SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs SET status='dead',error_code='MAX_ATTEMPTS_EXHAUSTED',
                lease_owner=NULL,lease_until=NULL,lease_token=NULL,heartbeat_at=NULL,
                row_version=row_version+1,updated_at=GREATEST(updated_at,v_now)
               WHERE tenant_id=p_tenant AND status='running' AND attempt>=max_attempts
                 AND lease_until<=v_now AND (p_job_type IS NULL OR job_type=p_job_type)
                 AND (p_owner IS NULL OR JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId'))=BIN_TO_UUID(p_owner,1));
              SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,job_type,payload_json,
                status,attempt,max_attempts,error_code,created_at,updated_at
                FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND status='dead'
                 AND error_code='MAX_ATTEMPTS_EXHAUSTED' AND updated_at=v_now;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_quarantine_unattributed_formal_jobs(
              IN p_tenant BINARY(16),IN p_job_type VARCHAR(120)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6); SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs j SET status='dead',error_code='COMMAND_OWNER_INVALID',
                lease_owner=NULL,lease_until=NULL,lease_token=NULL,heartbeat_at=NULL,
                row_version=row_version+1,updated_at=GREATEST(updated_at,v_now)
               WHERE j.tenant_id=p_tenant AND j.job_type=p_job_type
                 AND j.status IN ('queued','running') AND (
                   JSON_TYPE(JSON_EXTRACT(j.payload_json,'$.ownerUserId'))<>'STRING'
                   OR JSON_UNQUOTE(JSON_EXTRACT(j.payload_json,'$.ownerUserId')) NOT REGEXP '^[0-9a-fA-F-]{36}$'
                   OR NOT EXISTS(SELECT 1 FROM imaging_ai_users u WHERE u.tenant_id=j.tenant_id
                     AND BIN_TO_UUID(u.id,1)=LOWER(JSON_UNQUOTE(JSON_EXTRACT(j.payload_json,'$.ownerUserId'))))
                 );
              SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,job_type,payload_json,
                status,attempt,max_attempts,error_code,created_at,updated_at
                FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND status='dead'
                 AND error_code='COMMAND_OWNER_INVALID' AND updated_at=v_now;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_rename_conversation(
              IN p_tenant BINARY(16), IN p_owner BINARY(16), IN p_id BINARY(16),
              IN p_title VARCHAR(120), IN p_expected_version BIGINT
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              IF p_title='' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid conversation title'; END IF;
              UPDATE imaging_ai_conversations
                 SET title=p_title,row_version=row_version+1,
                     updated_at=GREATEST(updated_at,UTC_TIMESTAMP(6),COALESCE(last_message_at,created_at))
               WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND id=p_id
                 AND row_version=p_expected_version;
              IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conversation update rejected'; END IF;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_archive_conversation(
              IN p_tenant BINARY(16), IN p_owner BINARY(16), IN p_id BINARY(16),
              IN p_archived DATETIME(6), IN p_expected_version BIGINT
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              UPDATE imaging_ai_conversations
                 SET status='archived',archived_at=p_archived,row_version=row_version+1,
                     updated_at=GREATEST(updated_at,p_archived,UTC_TIMESTAMP(6),COALESCE(last_message_at,p_archived))
               WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND id=p_id
                 AND status='active' AND row_version=p_expected_version;
              IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conversation archive rejected'; END IF;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_claim_formal_job(
              IN p_tenant BINARY(16), IN p_worker VARCHAR(120), IN p_lease_seconds INT,
              IN p_job_type VARCHAR(120), IN p_owner BINARY(16)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6); DECLARE v_id BINARY(16) DEFAULT NULL;
              DECLARE v_token BINARY(16);
              IF p_lease_seconds<=0 OR p_lease_seconds>3600 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid lease duration';
              END IF;
              SET v_now=UTC_TIMESTAMP(6);
              SELECT id INTO v_id FROM imaging_ai_jobs FORCE INDEX (ix_imaging_ai_jobs_claim_projection)
               WHERE tenant_id=p_tenant AND claim_enabled=1 AND claim_ready_at<=v_now
                 AND available_at<=v_now AND attempt<max_attempts
                 AND (p_job_type IS NULL OR job_type=p_job_type)
                 AND (p_owner IS NULL OR JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId'))=BIN_TO_UUID(p_owner,1))
               ORDER BY priority DESC,available_at ASC,created_at ASC,id ASC
               LIMIT 1 FOR UPDATE SKIP LOCKED;
              IF v_id IS NULL THEN
                SELECT CAST(NULL AS CHAR(36)) job_id,CAST(NULL AS CHAR(36)) lease_token,CAST(NULL AS UNSIGNED) attempt;
              ELSE
                SET v_token=UUID_TO_BIN(UUID(),1);
                UPDATE imaging_ai_jobs SET status='running',attempt=attempt+1,lease_owner=p_worker,
                  lease_until=v_now+INTERVAL p_lease_seconds SECOND,lease_token=v_token,heartbeat_at=v_now,
                  row_version=row_version+1,updated_at=GREATEST(updated_at,v_now)
                 WHERE tenant_id=p_tenant AND id=v_id AND claim_enabled=1 AND claim_ready_at<=v_now
                   AND available_at<=v_now AND attempt<max_attempts;
                IF ROW_COUNT()=1 THEN
                  SELECT BIN_TO_UUID(v_id,1) job_id,BIN_TO_UUID(v_token,1) lease_token,attempt
                    FROM imaging_ai_jobs WHERE id=v_id;
                ELSE
                  SELECT CAST(NULL AS CHAR(36)) job_id,CAST(NULL AS CHAR(36)) lease_token,CAST(NULL AS UNSIGNED) attempt;
                END IF;
              END IF;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_finish_formal_job(
              IN p_tenant BINARY(16),IN p_job BINARY(16),IN p_worker VARCHAR(120),
              IN p_token BINARY(16),IN p_attempt INT,IN p_succeeded BOOLEAN,IN p_error VARCHAR(120)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6); SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs SET status=IF(p_succeeded,'succeeded','failed'),
                error_code=IF(p_succeeded,NULL,p_error),lease_owner=NULL,lease_until=NULL,
                lease_token=NULL,heartbeat_at=NULL,row_version=row_version+1,
                updated_at=GREATEST(updated_at,v_now)
               WHERE tenant_id=p_tenant AND id=p_job AND status='running' AND lease_owner=p_worker
                 AND lease_token=p_token AND attempt=p_attempt AND lease_until>v_now;
              SELECT ROW_COUNT() accepted;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_finish_dispatch_outcome_unknown(
              IN p_tenant BINARY(16),IN p_job BINARY(16),IN p_worker VARCHAR(120),
              IN p_token BINARY(16),IN p_attempt INT
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6); SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs SET status='dead',error_code='DIFY_DISPATCH_OUTCOME_UNKNOWN',
                lease_owner=NULL,lease_until=NULL,lease_token=NULL,heartbeat_at=NULL,
                row_version=row_version+1,updated_at=GREATEST(updated_at,v_now)
               WHERE tenant_id=p_tenant AND id=p_job AND status='running' AND lease_owner=p_worker
                 AND lease_token=p_token AND attempt=p_attempt AND lease_until>v_now;
              SELECT ROW_COUNT() accepted;
            END
            """
        )
    )


def downgrade() -> None:
    return
    for procedure in (
        "imaging_ai_finish_dispatch_outcome_unknown",
        "imaging_ai_finish_formal_job",
        "imaging_ai_quarantine_unattributed_formal_jobs",
        "imaging_ai_expire_exhausted_formal_jobs",
        "imaging_ai_claim_formal_job",
        "imaging_ai_archive_conversation",
        "imaging_ai_rename_conversation",
        "imaging_ai_create_conversation",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))

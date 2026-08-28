"""Move all high-risk job writes behind definer procedures.

The procedures deliberately do not start or commit transactions: the caller's
transaction remains the unit of atomicity for claim, lease, and fencing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0004_runtime_job_procedures"
down_revision: str | Sequence[str] | None = "0003_job_claim_projection_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Replaced by application-side transactions in mysql_runtime repositories.
    # Kept as a no-op revision so an existing 0002 lineage upgrades normally.
    return
    # MySQL DDL is non-transactional.  These guards make a locally interrupted
    # upgrade resumable before Alembic advances its version row.
    for procedure in (
        "imaging_ai_revoke_user_role",
        "imaging_ai_update_user_role_interval",
        "imaging_ai_finish_job",
        "imaging_ai_heartbeat_job",
        "imaging_ai_claim_job",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_claim_job(
              IN p_tenant_id BINARY(16), IN p_worker VARCHAR(120), IN p_lease_seconds INT
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6);
              DECLARE v_job_id BINARY(16) DEFAULT NULL;
              DECLARE v_token BINARY(16);
              IF p_lease_seconds <= 0 OR p_lease_seconds > 3600 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid lease duration';
              END IF;
              SET v_now = UTC_TIMESTAMP(6);
              SELECT id INTO v_job_id
                FROM imaging_ai_jobs FORCE INDEX (ix_imaging_ai_jobs_claim_projection)
               WHERE tenant_id=p_tenant_id
                 AND claim_enabled=1
                 AND claim_ready_at <= v_now
                 AND available_at <= v_now
                 AND attempt < max_attempts
               ORDER BY priority DESC, available_at ASC, created_at ASC, id ASC
               LIMIT 1 FOR UPDATE SKIP LOCKED;
              IF v_job_id IS NULL THEN
                SELECT CAST(NULL AS CHAR(36)) AS job_id,
                       CAST(NULL AS CHAR(36)) AS lease_token,
                       CAST(NULL AS UNSIGNED) AS attempt;
              ELSE
                SET v_token = UUID_TO_BIN(UUID(), 1);
                UPDATE imaging_ai_jobs
                   SET status='running', attempt=attempt+1, lease_owner=p_worker,
                       lease_until=v_now + INTERVAL p_lease_seconds SECOND,
                       lease_token=v_token, heartbeat_at=v_now, row_version=row_version+1
                 WHERE id=v_job_id AND tenant_id=p_tenant_id
                   AND claim_enabled=1 AND claim_ready_at <= v_now
                   AND available_at <= v_now AND attempt < max_attempts;
                IF ROW_COUNT() = 1 THEN
                  SELECT BIN_TO_UUID(v_job_id,1) AS job_id,
                         BIN_TO_UUID(v_token,1) AS lease_token,
                         attempt AS attempt
                    FROM imaging_ai_jobs WHERE id=v_job_id;
                ELSE
                  SELECT CAST(NULL AS CHAR(36)) AS job_id,
                         CAST(NULL AS CHAR(36)) AS lease_token,
                         CAST(NULL AS UNSIGNED) AS attempt;
                END IF;
              END IF;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_heartbeat_job(
              IN p_job_id BINARY(16), IN p_worker VARCHAR(120), IN p_lease_token BINARY(16),
              IN p_attempt INT, IN p_lease_seconds INT
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6);
              IF p_lease_seconds <= 0 OR p_lease_seconds > 3600 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid lease duration';
              END IF;
              SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs
                 SET lease_until=v_now + INTERVAL p_lease_seconds SECOND,
                     heartbeat_at=v_now, row_version=row_version+1
               WHERE id=p_job_id AND status='running' AND lease_owner=p_worker
                 AND lease_token=p_lease_token AND attempt=p_attempt AND lease_until > v_now;
              SELECT ROW_COUNT() AS accepted;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_finish_job(
              IN p_job_id BINARY(16), IN p_worker VARCHAR(120), IN p_lease_token BINARY(16),
              IN p_attempt INT, IN p_succeeded BOOLEAN
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_now DATETIME(6);
              SET v_now=UTC_TIMESTAMP(6);
              UPDATE imaging_ai_jobs
                 SET status=IF(p_succeeded, 'succeeded', 'failed'), lease_owner=NULL,
                     lease_until=NULL, lease_token=NULL, heartbeat_at=NULL,
                     row_version=row_version+1
               WHERE id=p_job_id AND status='running' AND lease_owner=p_worker
                 AND lease_token=p_lease_token AND attempt=p_attempt AND lease_until > v_now;
              SELECT ROW_COUNT() AS accepted;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_update_user_role_interval(
              IN p_id BINARY(16), IN p_from DATETIME(6), IN p_to DATETIME(6)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_tenant BINARY(16); DECLARE v_user BINARY(16);
              DECLARE v_role BINARY(16); DECLARE v_scope BINARY(16);
              IF p_to IS NOT NULL AND p_to <= p_from THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid role range';
              END IF;
              SELECT tenant_id,user_id,role_id,permission_scope_id
                INTO v_tenant,v_user,v_role,v_scope
                FROM imaging_ai_user_roles WHERE id=p_id AND status='active' FOR UPDATE;
              IF v_tenant IS NULL THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='active user role not found';
              END IF;
              SELECT user_id INTO @guard FROM imaging_ai_user_role_guards
               WHERE tenant_id=v_tenant AND user_id=v_user AND role_id=v_role
                 AND permission_scope_id=v_scope
               FOR UPDATE;
              IF EXISTS(SELECT 1 FROM imaging_ai_user_roles
                WHERE id<>p_id AND tenant_id=v_tenant AND user_id=v_user AND role_id=v_role
                  AND permission_scope_id=v_scope AND status='active'
                  AND valid_from < COALESCE(p_to, '9999-12-31 23:59:59.999999')
                  AND COALESCE(valid_to, '9999-12-31 23:59:59.999999') > p_from) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='active user role interval overlaps';
              END IF;
              UPDATE imaging_ai_user_roles SET valid_from=p_from,valid_to=p_to WHERE id=p_id;
              SELECT 1 AS accepted;
            END
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_revoke_user_role(IN p_id BINARY(16))
            SQL SECURITY DEFINER MODIFIES SQL DATA
            BEGIN
              UPDATE imaging_ai_user_roles SET status='revoked' WHERE id=p_id AND status='active';
              SELECT ROW_COUNT() AS accepted;
            END
            """
        )
    )


def downgrade() -> None:
    return
    for procedure in (
        "imaging_ai_revoke_user_role",
        "imaging_ai_update_user_role_interval",
        "imaging_ai_finish_job",
        "imaging_ai_heartbeat_job",
        "imaging_ai_claim_job",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))

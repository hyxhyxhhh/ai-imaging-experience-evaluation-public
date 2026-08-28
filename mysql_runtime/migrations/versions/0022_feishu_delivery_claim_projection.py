# ruff: noqa: E501
"""Index the Feishu delivery eligibility projection without changing delivery facts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

revision = "0022_feishu_claim_projection"
down_revision: str | Sequence[str] | None = "0021_feishu_ensure_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "imaging_ai_feishu_deliveries"


def upgrade() -> None:
    # MySQL DDL autocommits.  Make a retry after an interrupted upgrade safe.
    if context.is_offline_mode():
        existing_columns: set[str] = set()
        existing_indexes: set[str] = set()
    else:
        bind = op.get_bind()
        existing_columns = {
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema=DATABASE() AND table_name=:table"
                ),
                {"table": TABLE},
            )
        }
        existing_indexes = {item["name"] for item in sa.inspect(bind).get_indexes(TABLE)}
    if "claim_enabled" not in existing_columns:
        op.add_column(
            TABLE, sa.Column("claim_enabled", mysql.BOOLEAN, nullable=False, server_default="1")
        )
    if "claim_ready_at" not in existing_columns:
        op.add_column(
            TABLE,
            sa.Column(
                "claim_ready_at",
                mysql.DATETIME(fsp=6),
                nullable=False,
                server_default=sa.text("UTC_TIMESTAMP(6)"),
            ),
        )
    op.execute(sa.text("SET @imaging_ai_feishu_write=1"))
    op.execute(
        sa.text(
            "UPDATE imaging_ai_feishu_deliveries SET claim_enabled=CASE "
            "WHEN status IN ('delivered','terminal') THEN 0 ELSE 1 END, "
            "claim_ready_at=CASE WHEN status='leased' THEN lease_until ELSE next_attempt_at END"
        )
    )
    op.execute(sa.text("SET @imaging_ai_feishu_write=0"))
    if "ix_imaging_ai_feishu_delivery_claim_projection" not in existing_indexes:
        op.create_index(
            "ix_imaging_ai_feishu_delivery_claim_projection",
            TABLE,
            ["claim_enabled", "claim_ready_at", "next_attempt_at", "created_at", "id"],
        )
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_claim_projection_insert")
    )
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_claim_projection_update")
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_imaging_ai_feishu_delivery_claim_projection_insert "
            "BEFORE INSERT ON imaging_ai_feishu_deliveries FOR EACH ROW "
            "BEGIN SET NEW.claim_enabled=IF(NEW.status IN ('delivered','terminal'),0,1); "
            "SET NEW.claim_ready_at=IF(NEW.status='leased',NEW.lease_until,NEW.next_attempt_at); END"
        )
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_imaging_ai_feishu_delivery_claim_projection_update "
            "BEFORE UPDATE ON imaging_ai_feishu_deliveries FOR EACH ROW "
            "BEGIN SET NEW.claim_enabled=IF(NEW.status IN ('delivered','terminal'),0,1); "
            "SET NEW.claim_ready_at=IF(NEW.status='leased',NEW.lease_until,NEW.next_attempt_at); END"
        )
    )
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))
    op.execute(
        sa.text(
            """
CREATE PROCEDURE imaging_ai_feishu_claim_delivery(IN p_worker VARCHAR(120), IN p_lease_seconds INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_id BINARY(16) DEFAULT NULL; DECLARE v_token BINARY(16); DECLARE v_now DATETIME(6); DECLARE v_status VARCHAR(20); DECLARE v_attempt INT; DECLARE v_max INT;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  IF p_worker='' OR p_lease_seconds<=0 OR p_lease_seconds>3600 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SET v_now=UTC_TIMESTAMP(6);
  SELECT d.id,d.status,d.attempt,d.max_attempts INTO v_id,v_status,v_attempt,v_max
  FROM imaging_ai_feishu_deliveries d FORCE INDEX (ix_imaging_ai_feishu_delivery_claim_projection)
  JOIN imaging_ai_tenants t ON t.id=d.tenant_id AND t.status='active'
  JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=d.tenant_id AND a.app_id=d.app_id AND a.status='active'
  WHERE d.claim_enabled=1 AND d.claim_ready_at<=v_now
  ORDER BY d.next_attempt_at,d.created_at,d.id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF v_id IS NULL THEN SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSEIF v_status='leased' AND v_attempt>=v_max THEN
    SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='terminal',lease_owner=NULL,lease_until=NULL,lease_token=NULL,lease_projection_version=NULL,terminal_code='FEISHU_DELIVERY_OUTCOME_UNKNOWN',terminal_at=v_now,updated_at=v_now WHERE id=v_id;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,'terminal','FEISHU_DELIVERY_OUTCOME_UNKNOWN',v_now FROM imaging_ai_feishu_deliveries WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSE
    SET v_token=UUID_TO_BIN(UUID(),1); SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=p_worker,lease_until=DATE_ADD(v_now,INTERVAL p_lease_seconds SECOND),lease_token=v_token,lease_projection_version=projection_version,last_attempt_at=v_now,initial_delivery_started_at=IF(card_message_id IS NULL,COALESCE(initial_delivery_started_at,v_now),initial_delivery_started_at),updated_at=v_now WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id,BIN_TO_UUID(v_token,1) lease_token,attempt,lease_projection_version projection_version FROM imaging_ai_feishu_deliveries WHERE id=v_id;
  END IF;
END
"""
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_claim_projection_update")
    )
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_claim_projection_insert")
    )
    op.drop_index("ix_imaging_ai_feishu_delivery_claim_projection", table_name=TABLE)
    op.drop_column(TABLE, "claim_ready_at")
    op.drop_column(TABLE, "claim_enabled")

# ruff: noqa: E501
"""Controlled Feishu ingress/card delivery state machine for local MySQL PoC."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0009_phase3f_feishu_delivery"
down_revision: str | Sequence[str] | None = "0008_phase3e_dify_turns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def _role() -> str:
    value = op.get_context().config.attributes.get("runtime_role")
    if not isinstance(value, str):
        raise RuntimeError("validated MySQL runtime role is required")
    return value


def _database() -> str:
    value = op.get_context().config.attributes.get("database_name")
    if not isinstance(value, str):
        raise RuntimeError("validated MySQL database name is required")
    return value


def upgrade() -> None:
    op.create_table(
        "imaging_ai_phase3_feishu_ingress",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("message_id", sa.String(128), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id"),
        sa.UniqueConstraint("message_id"),
        sa.UniqueConstraint("fingerprint"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_feishu_deliveries",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("ingress_id", mysql.BINARY(16), nullable=False),
        sa.Column("command_id", mysql.BINARY(16), nullable=False),
        sa.Column("conversation_id", mysql.BINARY(16), nullable=False),
        sa.Column("reply_key", mysql.BINARY(16), nullable=False),
        sa.Column("card_key", mysql.BINARY(16), nullable=False),
        sa.Column("stage", sa.String(20), nullable=False),
        sa.Column("stage_rank", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("projection_json", mysql.JSON(), nullable=False),
        sa.Column("lease_owner", sa.String(120)),
        sa.Column("lease_until", mysql.DATETIME(fsp=6)),
        sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reply_message_id", sa.String(160)),
        sa.Column("card_message_id", sa.String(160)),
        sa.CheckConstraint(
            "stage IN ('queued','understanding','retrieving','validating','composing','final')"
        ),
        sa.CheckConstraint("stage_rank BETWEEN 0 AND 5"),
        sa.CheckConstraint(
            "(stage='queued' AND stage_rank=0) OR (stage='understanding' AND stage_rank=1) OR (stage='retrieving' AND stage_rank=2) OR (stage='validating' AND stage_rank=3) OR (stage='composing' AND stage_rank=4) OR (stage='final' AND stage_rank=5)"
        ),
        sa.CheckConstraint("status IN ('pending','leased','delivered','terminal')"),
        sa.CheckConstraint("JSON_TYPE(projection_json)='OBJECT'"),
        sa.ForeignKeyConstraint(["ingress_id"], ["imaging_ai_phase3_feishu_ingress.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ingress_id"),
        sa.UniqueConstraint("command_id"),
        sa.UniqueConstraint("reply_key"),
        sa.UniqueConstraint("card_key"),
        **_OPTIONS,
    )
    for t in ("imaging_ai_phase3_feishu_ingress", "imaging_ai_phase3_feishu_deliveries"):
        for e in ("INSERT", "UPDATE", "DELETE"):
            op.execute(
                sa.text(
                    f"CREATE TRIGGER trg_{t}_{e.lower()}_gate BEFORE {e} ON {t} FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu writes require a controlled procedure'; END IF; END"
                )
            )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_phase3_feishu_register(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_event VARCHAR(128),IN p_message VARCHAR(128),IN p_fingerprint VARCHAR(64)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN SET @imaging_ai_feishu_write=1; INSERT IGNORE INTO imaging_ai_phase3_feishu_ingress VALUES(p_id,p_tenant,p_event,p_message,p_fingerprint); SET @imaging_ai_feishu_write=NULL; END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_phase3_feishu_create_delivery(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_ingress BINARY(16),IN p_command BINARY(16),IN p_conversation BINARY(16),IN p_reply BINARY(16),IN p_card BINARY(16),IN p_projection JSON) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=NULL; RESIGNAL; END; SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_phase3_feishu_deliveries VALUES(p_id,p_tenant,p_ingress,p_command,p_conversation,p_reply,p_card,'queued',0,'pending',p_projection,NULL,NULL,0,NULL,NULL); SET @imaging_ai_feishu_write=NULL; END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_phase3_feishu_advance(IN p_id BINARY(16),IN p_stage VARCHAR(20),IN p_rank INT,IN p_projection JSON) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN DECLARE v_rank INT; DECLARE v_status VARCHAR(20); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=NULL; RESIGNAL; END; SELECT stage_rank,status INTO v_rank,v_status FROM imaging_ai_phase3_feishu_deliveries WHERE id=p_id FOR UPDATE; IF v_status='terminal' OR p_rank < v_rank THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu stage cannot regress or overwrite terminal'; END IF; SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_phase3_feishu_deliveries SET stage=p_stage,stage_rank=p_rank,projection_json=p_projection WHERE id=p_id; SET @imaging_ai_feishu_write=NULL; END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_phase3_feishu_claim(IN p_id BINARY(16),IN p_owner VARCHAR(120),IN p_seconds INT) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN DECLARE v_status VARCHAR(20); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=NULL; RESIGNAL; END; SELECT status INTO v_status FROM imaging_ai_phase3_feishu_deliveries WHERE id=p_id FOR UPDATE; IF v_status NOT IN ('pending','delivered') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery is not claimable'; END IF; SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_phase3_feishu_deliveries SET status='leased',lease_owner=p_owner,lease_until=DATE_ADD(UTC_TIMESTAMP(6),INTERVAL p_seconds SECOND),fencing_token=fencing_token+1 WHERE id=p_id; SET @imaging_ai_feishu_write=NULL; END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_phase3_feishu_succeed(IN p_id BINARY(16),IN p_owner VARCHAR(120),IN p_token BIGINT,IN p_reply VARCHAR(160),IN p_card VARCHAR(160)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=NULL; RESIGNAL; END; IF NOT EXISTS(SELECT 1 FROM imaging_ai_phase3_feishu_deliveries WHERE id=p_id AND status='leased' AND lease_owner=p_owner AND fencing_token=p_token AND lease_until>UTC_TIMESTAMP(6) AND (reply_message_id IS NULL OR reply_message_id=p_reply) AND (card_message_id IS NULL OR card_message_id=p_card)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu fenced delivery write rejected'; END IF; SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_phase3_feishu_deliveries SET status='delivered',lease_owner=NULL,lease_until=NULL,reply_message_id=p_reply,card_message_id=p_card WHERE id=p_id; SET @imaging_ai_feishu_write=NULL; END"""
        )
    )
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        d, r = _database(), _role()
        for t in ("imaging_ai_phase3_feishu_ingress", "imaging_ai_phase3_feishu_deliveries"):
            op.execute(sa.text(f"GRANT SELECT ON `{d}`.`{t}` TO `{r}`@`127.0.0.1`"))
        for p in (
            "imaging_ai_phase3_feishu_register",
            "imaging_ai_phase3_feishu_create_delivery",
            "imaging_ai_phase3_feishu_advance",
            "imaging_ai_phase3_feishu_claim",
            "imaging_ai_phase3_feishu_succeed",
        ):
            op.execute(sa.text(f"GRANT EXECUTE ON PROCEDURE `{d}`.`{p}` TO `{r}`@`127.0.0.1`"))


def downgrade() -> None:
    for p in (
        "imaging_ai_phase3_feishu_succeed",
        "imaging_ai_phase3_feishu_claim",
        "imaging_ai_phase3_feishu_advance",
        "imaging_ai_phase3_feishu_create_delivery",
        "imaging_ai_phase3_feishu_register",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {p}"))
    for t in ("imaging_ai_phase3_feishu_deliveries", "imaging_ai_phase3_feishu_ingress"):
        for e in ("INSERT", "UPDATE", "DELETE"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{t}_{e.lower()}_gate"))
    op.drop_table("imaging_ai_phase3_feishu_deliveries")
    op.drop_table("imaging_ai_phase3_feishu_ingress")

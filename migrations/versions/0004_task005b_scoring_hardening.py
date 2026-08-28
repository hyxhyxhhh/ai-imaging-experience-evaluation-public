"""Harden the bounded scoring rule and reverse-clearance boundaries.

Revision ID: 0004_task005b_scoring_hardening
Revises: 0003_task005b_scoring_slice
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_task005b_scoring_hardening"
down_revision: str | None = "0003_task005b_scoring_slice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_scoring_rules_non_executable_registered"),
        "scoring_rules",
        schema=SCHEMA,
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_scoring_rules_publication_executable_matrix"),
        "scoring_rules",
        "(executable AND publication_status = 'published') OR "
        "((NOT executable) AND publication_status = 'registered_not_executable')",
        schema=SCHEMA,
    )
    op.execute(_scope_clearance_reduction_function(include_scoring=True))


def downgrade() -> None:
    op.execute(_scope_clearance_reduction_function(include_scoring=False))
    op.drop_constraint(
        op.f("ck_scoring_rules_publication_executable_matrix"),
        "scoring_rules",
        schema=SCHEMA,
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_scoring_rules_non_executable_registered"),
        "scoring_rules",
        "executable OR publication_status = 'registered_not_executable'",
        schema=SCHEMA,
    )


def _scope_clearance_reduction_function(*, include_scoring: bool) -> sa.TextClause:
    scoring_checks = ""
    if include_scoring:
        scoring_checks = f"""
                       OR EXISTS (
                           SELECT 1
                             FROM {SCHEMA}.scoring_sources AS scoring_source
                            WHERE scoring_source.tenant_id = NEW.tenant_id
                              AND scoring_source.permission_scope_id = NEW.id
                              AND (CASE scoring_source.classification
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                                   END)
                                  > (CASE NEW.classification_clearance
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                     END)
                       )
                       OR EXISTS (
                           SELECT 1
                             FROM {SCHEMA}.scoring_results AS scoring_result
                            WHERE scoring_result.tenant_id = NEW.tenant_id
                              AND scoring_result.permission_scope_id = NEW.id
                              AND (CASE scoring_result.classification
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                                   END)
                                  > (CASE NEW.classification_clearance
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                     END)
                       )
        """
    return sa.text(
        f"""
        CREATE OR REPLACE FUNCTION {SCHEMA}.enforce_scope_clearance_reduction()
        RETURNS trigger
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog, {SCHEMA}
        AS $function$
        BEGIN
            IF NEW.classification_clearance IS DISTINCT FROM OLD.classification_clearance
               AND (
                   EXISTS (
                       SELECT 1
                         FROM {SCHEMA}.conversations AS conversation
                        WHERE conversation.tenant_id = NEW.tenant_id
                          AND conversation.permission_scope_id = NEW.id
                          AND (CASE conversation.classification
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                               END)
                              > (CASE NEW.classification_clearance
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                 END)
                   )
                   OR EXISTS (
                       SELECT 1
                         FROM {SCHEMA}.conversation_messages AS message
                        WHERE message.tenant_id = NEW.tenant_id
                          AND message.permission_scope_id = NEW.id
                          AND (CASE message.classification
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                               END)
                              > (CASE NEW.classification_clearance
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                 END)
                   )
                   {scoring_checks}
               ) THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    MESSAGE = 'permission scope clearance is below an existing resource',
                    CONSTRAINT = 'scope_clearance_reduction_enforced';
            END IF;
            RETURN NEW;
        END;
        $function$
        """
    )

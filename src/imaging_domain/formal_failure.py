"""Finite fixed-code boundary for persisted formal terminal failures."""

from __future__ import annotations

from collections.abc import Collection

FORMAL_PROVIDER_ERROR_CODES = frozenset(
    {
        "ADVISOR_MODEL_OUTPUT_REJECTED",
        "DIFY_ASSISTANT_PAYLOAD_INVALID",
        "DIFY_CITATION_BRANCH_INVALID",
        "DIFY_CITATION_REQUIRED",
        "DIFY_CONFLICT_CITATIONS_INVALID",
        "DIFY_CONTENT_ENCODING_UNSUPPORTED",
        "DIFY_CONVERSATION_MISMATCH",
        "DIFY_DATASET_MISMATCH",
        "DIFY_FORMAL_ANSWER_JSON_INVALID",
        "DIFY_FORMAL_ASSISTANT_PAYLOAD_MISSING",
        "DIFY_FORMAL_CONTEXT_REQUIRED",
        "DIFY_FORMAL_ENVELOPE_SHAPE_INVALID",
        "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
        "DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
        "DIFY_FORMAL_TASK_ID_MISSING",
        "DIFY_FORMAL_WORKFLOW_DATA_INVALID",
        "DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE",
        "DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID",
        "DIFY_HISTORY_CONTENT_ENCODING_UNSUPPORTED",
        "DIFY_HISTORY_HTTP_ERROR",
        "DIFY_HISTORY_INVALID",
        "DIFY_HISTORY_LIMIT_EXCEEDED",
        "DIFY_HISTORY_NETWORK_ERROR",
        "DIFY_HISTORY_TIMEOUT",
        "DIFY_HTTP_ERROR",
        "DIFY_NETWORK_ERROR",
        "DIFY_ADVISOR_CONTENT_ENCODING_UNSUPPORTED",
        "DIFY_ADVISOR_CONTENT_TYPE_INVALID",
        "DIFY_ADVISOR_HTTP_ERROR",
        "DIFY_ADVISOR_MODEL_INPUT_REJECTED",
        "DIFY_ADVISOR_NETWORK_ERROR",
        "DIFY_ADVISOR_OUTPUT_INVALID",
        "DIFY_ADVISOR_PRIVATE_REASONING_REJECTED",
        "DIFY_ADVISOR_RESPONSE_INVALID",
        "DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED",
        "DIFY_ADVISOR_STREAM_DUPLICATE",
        "DIFY_ADVISOR_STREAM_ERROR",
        "DIFY_ADVISOR_STREAM_INCOMPLETE",
        "DIFY_ADVISOR_STREAM_INVALID",
        "DIFY_ADVISOR_STREAM_UNKNOWN_EVENT",
        "DIFY_ADVISOR_TIMEOUT",
        "DIFY_ADVISOR_TRACE_INVALID",
        "DIFY_ADVISOR_TRACE_MISMATCH",
        "DIFY_PROVIDER_TASK_REQUIRED",
        "DIFY_PUBLIC_ANSWER_REQUIRED",
        "DIFY_QUERY_ENVELOPE_TOO_LARGE",
        "DIFY_STREAM_ERROR",
        "DIFY_STREAM_INCOMPLETE",
        "DIFY_STREAM_INVALID",
        "DIFY_STREAM_LIMIT_EXCEEDED",
        "PROVIDER_CONTEXT_INVALID",
        "PROVIDER_FAILURE",
        "PROVIDER_NOT_CONFIGURED",
        "PROVIDER_OUTPUT_INVALID",
        "PROVIDER_READINESS_FAILED",
        "PROVIDER_TIMEOUT",
    }
)
FORMAL_REPOSITORY_ERROR_CODES = frozenset(
    {
        "ENTITY_NOT_FOUND",
        "DIFY_ASSISTANT_PAYLOAD_INVALID",
        "DIFY_PROVIDER_TASK_REQUIRED",
        "DIFY_RESULT_BINDING_FAILED",
        "DIFY_TURN_CONFLICT",
        "DIFY_TURN_QUERY_FAILED",
        "DIFY_TURN_WRITE_FAILED",
    }
)
FORMAL_TERMINAL_ERROR_CODES = frozenset(
    {
        *FORMAL_PROVIDER_ERROR_CODES,
        *FORMAL_REPOSITORY_ERROR_CODES,
        "COMMAND_PROCESSING_FAILED",
        "ENTITY_NOT_FOUND",
        "DIFY_DISPATCH_OUTCOME_UNKNOWN",
        "OUTPUT_PROCESSING_FAILED",
        "OUTPUT_VALIDATION_FAILED",
    }
)


def is_fixed_formal_error_code(value: str | None) -> bool:
    return value in FORMAL_TERMINAL_ERROR_CODES


def sanitize_fixed_formal_error_code(
    value: str | None,
    *,
    fallback: str,
    allowed_codes: Collection[str] | None = None,
) -> str:
    if not is_fixed_formal_error_code(fallback):
        raise ValueError("formal failure fallback must be a fixed code")
    if not is_fixed_formal_error_code(value):
        return fallback
    if allowed_codes is not None and value not in allowed_codes:
        return fallback
    assert value is not None
    return value

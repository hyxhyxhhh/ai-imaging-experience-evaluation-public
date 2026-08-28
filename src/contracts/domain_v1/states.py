"""Pure state-machine contracts; no persistence or command side effects."""

from collections.abc import Mapping
from enum import StrEnum

from contracts.domain_v1.enums import ReportStatus


class StateMachine(StrEnum):
    KNOWLEDGE_PUBLICATION = "knowledge_publication"
    TEST_RUN = "test_run"
    WORKFLOW_RUN = "workflow_run"
    WORKFLOW_NODE = "workflow_node"
    COMPARISON_RUN = "comparison_run"
    FINDING = "finding"
    REPORT = "report"
    CHANNEL = "channel"


class KnowledgePublicationState(StrEnum):
    REGISTERED = "registered"
    FETCHING = "fetching"
    FETCHED = "fetched"
    PARSING = "parsing"
    PARSED = "parsed"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    BUILDING = "building"
    PUBLISHED = "published"
    RETURNED = "returned"
    REJECTED = "rejected"
    TEST_RUN_ONLY = "test_run_only"
    SUPERSEDED = "superseded"
    REVOKED = "revoked"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLED = "cancelled"
    QUARANTINED = "quarantined"
    ARCHIVED = "archived"
    EXPIRED = "expired"


class TestRunState(StrEnum):
    DRAFT = "draft"
    VALIDATING = "validating"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    INVALID = "invalid"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    FAILED = "failed"
    RETRYING = "retrying"
    ARCHIVED = "archived"


class WorkflowRunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    COMPLETED = "completed"
    INSUFFICIENT_DATA = "insufficient_data"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class WorkflowNodeState(StrEnum):
    PENDING = "pending"
    RUNNABLE = "runnable"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    WAITING_HUMAN = "waiting_human"


class ComparisonRunState(StrEnum):
    DRAFT = "draft"
    VALIDATING = "validating"
    READY = "ready"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    COMPLETED = "completed"
    INCOMPARABLE = "incomparable"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class FindingState(StrEnum):
    CANDIDATE = "candidate"
    REVIEW_REQUIRED = "review_required"
    ACCEPTED = "accepted"
    CORRECTED = "corrected"
    REJECTED = "rejected"
    INSUFFICIENT_DATA = "insufficient_data"
    INCLUDED_IN_REPORT = "included_in_report"


class ChannelState(StrEnum):
    RECEIVED = "received"
    DEDUPLICATED = "deduplicated"
    AUTHORIZED = "authorized"
    ROUTED = "routed"
    PROCESSING = "processing"
    REPLIED = "replied"
    FAILED = "failed"
    RETRYING = "retrying"
    IGNORED = "ignored"
    DENIED = "denied"


def _map[E: StrEnum](
    enum_type: type[E],
    transitions: Mapping[E, frozenset[E]],
) -> dict[E, frozenset[E]]:
    return {state: transitions.get(state, frozenset()) for state in enum_type}


KNOWLEDGE_PUBLICATION_TRANSITIONS = _map(
    KnowledgePublicationState,
    {
        KnowledgePublicationState.REGISTERED: frozenset(
            {KnowledgePublicationState.FETCHING, KnowledgePublicationState.CANCELLED}
        ),
        KnowledgePublicationState.FETCHING: frozenset(
            {KnowledgePublicationState.FETCHED, KnowledgePublicationState.FAILED}
        ),
        KnowledgePublicationState.FETCHED: frozenset(
            {KnowledgePublicationState.PARSING, KnowledgePublicationState.QUARANTINED}
        ),
        KnowledgePublicationState.PARSING: frozenset(
            {KnowledgePublicationState.PARSED, KnowledgePublicationState.FAILED}
        ),
        KnowledgePublicationState.PARSED: frozenset(
            {KnowledgePublicationState.AWAITING_REVIEW}
        ),
        KnowledgePublicationState.AWAITING_REVIEW: frozenset(
            {
                KnowledgePublicationState.APPROVED,
                KnowledgePublicationState.RETURNED,
                KnowledgePublicationState.REJECTED,
                KnowledgePublicationState.TEST_RUN_ONLY,
            }
        ),
        KnowledgePublicationState.RETURNED: frozenset(
            {
                KnowledgePublicationState.AWAITING_REVIEW,
                KnowledgePublicationState.REJECTED,
            }
        ),
        KnowledgePublicationState.APPROVED: frozenset(
            {KnowledgePublicationState.BUILDING}
        ),
        KnowledgePublicationState.BUILDING: frozenset(
            {KnowledgePublicationState.PUBLISHED, KnowledgePublicationState.FAILED}
        ),
        KnowledgePublicationState.FAILED: frozenset(
            {
                KnowledgePublicationState.RETRYING,
                KnowledgePublicationState.CANCELLED,
            }
        ),
        KnowledgePublicationState.RETRYING: frozenset(
            {
                KnowledgePublicationState.FETCHING,
                KnowledgePublicationState.PARSING,
                KnowledgePublicationState.BUILDING,
            }
        ),
        KnowledgePublicationState.PUBLISHED: frozenset(
            {KnowledgePublicationState.SUPERSEDED, KnowledgePublicationState.REVOKED}
        ),
        KnowledgePublicationState.REJECTED: frozenset(
            {KnowledgePublicationState.ARCHIVED}
        ),
        KnowledgePublicationState.TEST_RUN_ONLY: frozenset(
            {KnowledgePublicationState.EXPIRED}
        ),
    },
)

TEST_RUN_TRANSITIONS = _map(
    TestRunState,
    {
        TestRunState.DRAFT: frozenset({TestRunState.VALIDATING}),
        TestRunState.VALIDATING: frozenset({TestRunState.READY, TestRunState.INVALID}),
        TestRunState.INVALID: frozenset({TestRunState.VALIDATING}),
        TestRunState.READY: frozenset({TestRunState.RUNNING}),
        TestRunState.RUNNING: frozenset(
            {TestRunState.COMPLETED, TestRunState.CANCELLING, TestRunState.FAILED}
        ),
        TestRunState.CANCELLING: frozenset({TestRunState.CANCELLED}),
        TestRunState.FAILED: frozenset({TestRunState.RETRYING}),
        TestRunState.RETRYING: frozenset({TestRunState.RUNNING}),
        TestRunState.COMPLETED: frozenset({TestRunState.ARCHIVED}),
    },
)

WORKFLOW_RUN_TRANSITIONS = _map(
    WorkflowRunState,
    {
        WorkflowRunState.QUEUED: frozenset(
            {WorkflowRunState.RUNNING, WorkflowRunState.CANCELLING}
        ),
        WorkflowRunState.RUNNING: frozenset(
            {
                WorkflowRunState.AWAITING_REVIEW,
                WorkflowRunState.INSUFFICIENT_DATA,
                WorkflowRunState.FAILED,
                WorkflowRunState.CANCELLING,
            }
        ),
        WorkflowRunState.AWAITING_REVIEW: frozenset(
            {WorkflowRunState.COMPLETED, WorkflowRunState.CANCELLED}
        ),
        WorkflowRunState.INSUFFICIENT_DATA: frozenset({WorkflowRunState.COMPLETED}),
        WorkflowRunState.FAILED: frozenset({WorkflowRunState.RETRYING}),
        WorkflowRunState.RETRYING: frozenset({WorkflowRunState.RUNNING}),
        WorkflowRunState.CANCELLING: frozenset({WorkflowRunState.CANCELLED}),
    },
)

WORKFLOW_NODE_TRANSITIONS = _map(
    WorkflowNodeState,
    {
        WorkflowNodeState.PENDING: frozenset(
            {
                WorkflowNodeState.RUNNABLE,
                WorkflowNodeState.SKIPPED,
                WorkflowNodeState.CANCELLED,
            }
        ),
        WorkflowNodeState.RUNNABLE: frozenset(
            {
                WorkflowNodeState.RUNNING,
                WorkflowNodeState.SKIPPED,
                WorkflowNodeState.CANCELLED,
            }
        ),
        WorkflowNodeState.RUNNING: frozenset(
            {
                WorkflowNodeState.SUCCEEDED,
                WorkflowNodeState.FAILED,
                WorkflowNodeState.CANCELLED,
                WorkflowNodeState.WAITING_HUMAN,
            }
        ),
        WorkflowNodeState.WAITING_HUMAN: frozenset(
            {
                WorkflowNodeState.SUCCEEDED,
                WorkflowNodeState.FAILED,
                WorkflowNodeState.CANCELLED,
            }
        ),
    },
)

COMPARISON_RUN_TRANSITIONS = _map(
    ComparisonRunState,
    {
        ComparisonRunState.DRAFT: frozenset({ComparisonRunState.VALIDATING}),
        ComparisonRunState.VALIDATING: frozenset(
            {ComparisonRunState.READY, ComparisonRunState.INCOMPARABLE}
        ),
        ComparisonRunState.READY: frozenset({ComparisonRunState.RUNNING}),
        ComparisonRunState.RUNNING: frozenset(
            {
                ComparisonRunState.AWAITING_REVIEW,
                ComparisonRunState.FAILED,
                ComparisonRunState.CANCELLING,
            }
        ),
        ComparisonRunState.AWAITING_REVIEW: frozenset(
            {ComparisonRunState.COMPLETED, ComparisonRunState.CANCELLING}
        ),
        ComparisonRunState.INCOMPARABLE: frozenset({ComparisonRunState.COMPLETED}),
        ComparisonRunState.FAILED: frozenset({ComparisonRunState.RETRYING}),
        ComparisonRunState.RETRYING: frozenset({ComparisonRunState.RUNNING}),
        ComparisonRunState.CANCELLING: frozenset({ComparisonRunState.CANCELLED}),
    },
)

FINDING_TRANSITIONS = _map(
    FindingState,
    {
        FindingState.CANDIDATE: frozenset({FindingState.REVIEW_REQUIRED}),
        FindingState.REVIEW_REQUIRED: frozenset(
            {
                FindingState.ACCEPTED,
                FindingState.CORRECTED,
                FindingState.REJECTED,
                FindingState.INSUFFICIENT_DATA,
            }
        ),
        FindingState.ACCEPTED: frozenset({FindingState.INCLUDED_IN_REPORT}),
        FindingState.CORRECTED: frozenset({FindingState.INCLUDED_IN_REPORT}),
    },
)

REPORT_TRANSITIONS = _map(
    ReportStatus,
    {
        ReportStatus.DRAFT: frozenset({ReportStatus.PENDING_REVIEW, ReportStatus.VOID}),
        ReportStatus.PENDING_REVIEW: frozenset(
            {ReportStatus.APPROVED, ReportStatus.RETURNED}
        ),
        ReportStatus.APPROVED: frozenset(
            {ReportStatus.PUBLISHED, ReportStatus.REVOKED}
        ),
        ReportStatus.PUBLISHED: frozenset(
            {ReportStatus.ARCHIVED, ReportStatus.REVOKED}
        ),
    },
)

CHANNEL_TRANSITIONS = _map(
    ChannelState,
    {
        ChannelState.RECEIVED: frozenset({ChannelState.DEDUPLICATED}),
        ChannelState.DEDUPLICATED: frozenset(
            {ChannelState.AUTHORIZED, ChannelState.DENIED}
        ),
        ChannelState.AUTHORIZED: frozenset({ChannelState.ROUTED}),
        ChannelState.ROUTED: frozenset(
            {ChannelState.PROCESSING, ChannelState.IGNORED}
        ),
        ChannelState.PROCESSING: frozenset(
            {ChannelState.REPLIED, ChannelState.FAILED}
        ),
        ChannelState.FAILED: frozenset({ChannelState.RETRYING}),
        ChannelState.RETRYING: frozenset({ChannelState.PROCESSING}),
    },
)

type StateValue = (
    KnowledgePublicationState
    | TestRunState
    | WorkflowRunState
    | WorkflowNodeState
    | ComparisonRunState
    | FindingState
    | ReportStatus
    | ChannelState
)

_STATE_ENUMS: dict[StateMachine, type[StrEnum]] = {
    StateMachine.KNOWLEDGE_PUBLICATION: KnowledgePublicationState,
    StateMachine.TEST_RUN: TestRunState,
    StateMachine.WORKFLOW_RUN: WorkflowRunState,
    StateMachine.WORKFLOW_NODE: WorkflowNodeState,
    StateMachine.COMPARISON_RUN: ComparisonRunState,
    StateMachine.FINDING: FindingState,
    StateMachine.REPORT: ReportStatus,
    StateMachine.CHANNEL: ChannelState,
}


def _stringify[E: StrEnum](
    transitions: Mapping[E, frozenset[E]],
) -> dict[str, frozenset[str]]:
    return {
        state.value: frozenset(target.value for target in targets)
        for state, targets in transitions.items()
    }


_TRANSITION_VALUES: dict[StateMachine, Mapping[str, frozenset[str]]] = {
    StateMachine.KNOWLEDGE_PUBLICATION: _stringify(
        KNOWLEDGE_PUBLICATION_TRANSITIONS
    ),
    StateMachine.TEST_RUN: _stringify(TEST_RUN_TRANSITIONS),
    StateMachine.WORKFLOW_RUN: _stringify(WORKFLOW_RUN_TRANSITIONS),
    StateMachine.WORKFLOW_NODE: _stringify(WORKFLOW_NODE_TRANSITIONS),
    StateMachine.COMPARISON_RUN: _stringify(COMPARISON_RUN_TRANSITIONS),
    StateMachine.FINDING: _stringify(FINDING_TRANSITIONS),
    StateMachine.REPORT: _stringify(REPORT_TRANSITIONS),
    StateMachine.CHANNEL: _stringify(CHANNEL_TRANSITIONS),
}


class InvalidStateTransition(ValueError):
    """Raised when a state is unknown or a transition is not allowed."""


def _coerce_machine(machine: StateMachine | str) -> StateMachine:
    try:
        return StateMachine(machine)
    except ValueError as exc:
        raise InvalidStateTransition("unknown state machine") from exc


def _coerce_state(machine: StateMachine, state: StateValue | str) -> StrEnum:
    try:
        return _STATE_ENUMS[machine](state)
    except ValueError as exc:
        raise InvalidStateTransition(f"unknown state for {machine.value}") from exc


def allowed_transitions(
    machine: StateMachine | str,
    current: StateValue | str,
) -> frozenset[str]:
    selected = _coerce_machine(machine)
    source = _coerce_state(selected, current)
    return _TRANSITION_VALUES[selected][source.value]


def can_transition(
    machine: StateMachine | str,
    current: StateValue | str,
    target: StateValue | str,
) -> bool:
    try:
        selected = _coerce_machine(machine)
        destination = _coerce_state(selected, target)
        return destination.value in allowed_transitions(selected, current)
    except InvalidStateTransition:
        return False


def validate_transition(
    machine: StateMachine | str,
    current: StateValue | str,
    target: StateValue | str,
) -> None:
    selected = _coerce_machine(machine)
    source = _coerce_state(selected, current)
    destination = _coerce_state(selected, target)
    if destination.value not in _TRANSITION_VALUES[selected][source.value]:
        raise InvalidStateTransition(
            f"invalid {selected.value} transition: {source.value} -> {destination.value}"
        )


def is_terminal_state(
    machine: StateMachine | str,
    state: StateValue | str,
) -> bool:
    return not allowed_transitions(machine, state)

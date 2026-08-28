"""Exhaustive legal-transition and representative adversarial state tests."""

from collections.abc import Mapping
from enum import StrEnum

import pytest

from contracts.domain_v1.enums import ReportStatus
from contracts.domain_v1.states import (
    CHANNEL_TRANSITIONS,
    COMPARISON_RUN_TRANSITIONS,
    FINDING_TRANSITIONS,
    KNOWLEDGE_PUBLICATION_TRANSITIONS,
    REPORT_TRANSITIONS,
    TEST_RUN_TRANSITIONS,
    WORKFLOW_NODE_TRANSITIONS,
    WORKFLOW_RUN_TRANSITIONS,
    ChannelState,
    ComparisonRunState,
    InvalidStateTransition,
    KnowledgePublicationState,
    StateMachine,
    WorkflowNodeState,
    WorkflowRunState,
    can_transition,
    is_terminal_state,
    validate_transition,
)
from contracts.domain_v1.states import TestRunState as DomainTestRunState

ALL_LEGAL_TRANSITIONS: list[tuple[StateMachine, str, str]] = []
for machine, transitions in (
    (StateMachine.KNOWLEDGE_PUBLICATION, KNOWLEDGE_PUBLICATION_TRANSITIONS),
    (StateMachine.TEST_RUN, TEST_RUN_TRANSITIONS),
    (StateMachine.WORKFLOW_RUN, WORKFLOW_RUN_TRANSITIONS),
    (StateMachine.WORKFLOW_NODE, WORKFLOW_NODE_TRANSITIONS),
    (StateMachine.COMPARISON_RUN, COMPARISON_RUN_TRANSITIONS),
    (StateMachine.FINDING, FINDING_TRANSITIONS),
    (StateMachine.REPORT, REPORT_TRANSITIONS),
    (StateMachine.CHANNEL, CHANNEL_TRANSITIONS),
):
    ALL_LEGAL_TRANSITIONS.extend(
        (machine, source.value, target.value)
        for source, targets in transitions.items()
        for target in targets
    )

TERMINAL_STATES = [
    (StateMachine.KNOWLEDGE_PUBLICATION, KnowledgePublicationState.SUPERSEDED),
    (StateMachine.KNOWLEDGE_PUBLICATION, KnowledgePublicationState.REVOKED),
    (StateMachine.KNOWLEDGE_PUBLICATION, KnowledgePublicationState.CANCELLED),
    (StateMachine.TEST_RUN, DomainTestRunState.ARCHIVED),
    (StateMachine.TEST_RUN, DomainTestRunState.CANCELLED),
    (StateMachine.WORKFLOW_RUN, WorkflowRunState.COMPLETED),
    (StateMachine.WORKFLOW_RUN, WorkflowRunState.CANCELLED),
    (StateMachine.WORKFLOW_NODE, WorkflowNodeState.SUCCEEDED),
    (StateMachine.WORKFLOW_NODE, WorkflowNodeState.FAILED),
    (StateMachine.COMPARISON_RUN, ComparisonRunState.COMPLETED),
    (StateMachine.COMPARISON_RUN, ComparisonRunState.CANCELLED),
    (StateMachine.REPORT, ReportStatus.ARCHIVED),
    (StateMachine.REPORT, ReportStatus.RETURNED),
    (StateMachine.REPORT, ReportStatus.REVOKED),
    (StateMachine.CHANNEL, ChannelState.REPLIED),
    (StateMachine.CHANNEL, ChannelState.DENIED),
]

@pytest.mark.parametrize(("machine", "source", "target"), ALL_LEGAL_TRANSITIONS)
def test_every_declared_transition_is_accepted(
    machine: StateMachine, source: str, target: str
) -> None:
    assert can_transition(machine, source, target)
    validate_transition(machine, source, target)


@pytest.mark.parametrize(("machine", "state"), TERMINAL_STATES)
def test_terminal_states_cannot_exit(machine: StateMachine, state: object) -> None:
    assert is_terminal_state(machine, str(state))
    assert not can_transition(machine, str(state), "running")


def _assert_terminal_map[E: StrEnum](
    machine: StateMachine,
    transitions: Mapping[E, frozenset[E]],
) -> None:
    for state, targets in transitions.items():
        assert is_terminal_state(machine, state) is (not targets)


def test_every_state_with_no_outgoing_transition_is_terminal() -> None:
    _assert_terminal_map(
        StateMachine.KNOWLEDGE_PUBLICATION,
        KNOWLEDGE_PUBLICATION_TRANSITIONS,
    )
    _assert_terminal_map(StateMachine.TEST_RUN, TEST_RUN_TRANSITIONS)
    _assert_terminal_map(StateMachine.WORKFLOW_RUN, WORKFLOW_RUN_TRANSITIONS)
    _assert_terminal_map(StateMachine.WORKFLOW_NODE, WORKFLOW_NODE_TRANSITIONS)
    _assert_terminal_map(StateMachine.COMPARISON_RUN, COMPARISON_RUN_TRANSITIONS)
    _assert_terminal_map(StateMachine.FINDING, FINDING_TRANSITIONS)
    _assert_terminal_map(StateMachine.REPORT, REPORT_TRANSITIONS)
    _assert_terminal_map(StateMachine.CHANNEL, CHANNEL_TRANSITIONS)


@pytest.mark.parametrize(
    ("machine", "source", "target"),
    [
        (StateMachine.KNOWLEDGE_PUBLICATION, "registered", "published"),
        (StateMachine.TEST_RUN, "draft", "completed"),
        (StateMachine.WORKFLOW_RUN, "queued", "completed"),
        (StateMachine.WORKFLOW_NODE, "pending", "succeeded"),
        (StateMachine.COMPARISON_RUN, "draft", "completed"),
        (StateMachine.FINDING, "candidate", "accepted"),
        (StateMachine.REPORT, "draft", "published"),
        (StateMachine.CHANNEL, "received", "replied"),
    ],
)
def test_representative_illegal_jumps_are_rejected(
    machine: StateMachine, source: str, target: str
) -> None:
    assert not can_transition(machine, source, target)
    with pytest.raises(InvalidStateTransition, match="invalid"):
        validate_transition(machine, source, target)


def test_failure_retry_cancel_and_human_gate_paths_are_explicit() -> None:
    paths = [
        (StateMachine.TEST_RUN, "failed", "retrying"),
        (StateMachine.TEST_RUN, "retrying", "running"),
        (StateMachine.TEST_RUN, "running", "cancelling"),
        (StateMachine.TEST_RUN, "cancelling", "cancelled"),
        (StateMachine.WORKFLOW_RUN, "running", "awaiting_review"),
        (StateMachine.WORKFLOW_NODE, "running", "waiting_human"),
        (StateMachine.WORKFLOW_NODE, "waiting_human", "succeeded"),
        (StateMachine.COMPARISON_RUN, "failed", "retrying"),
        (StateMachine.CHANNEL, "failed", "retrying"),
        (StateMachine.KNOWLEDGE_PUBLICATION, "failed", "cancelled"),
    ]
    assert all(can_transition(*path) for path in paths)


def test_returned_report_version_is_terminal_and_cannot_be_reopened() -> None:
    assert is_terminal_state(StateMachine.REPORT, ReportStatus.RETURNED)
    assert not can_transition(StateMachine.REPORT, "returned", "draft")
    with pytest.raises(InvalidStateTransition, match="invalid"):
        validate_transition(StateMachine.REPORT, "returned", "draft")


@pytest.mark.parametrize(
    ("machine", "source", "target"),
    [
        ("unknown_machine", "draft", "ready"),
        (StateMachine.TEST_RUN, "not_a_state", "ready"),
        (StateMachine.TEST_RUN, "draft", "not_a_state"),
    ],
)
def test_unknown_machine_or_state_is_rejected(
    machine: StateMachine | str, source: str, target: str
) -> None:
    assert not can_transition(machine, source, target)
    with pytest.raises(InvalidStateTransition, match="unknown"):
        validate_transition(machine, source, target)

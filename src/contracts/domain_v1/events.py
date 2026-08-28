"""Domain event envelope and deterministic linear-sequence validation."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from contracts.domain_v1.common import (
    AwareDatetime,
    ContractV1Model,
    Identifier,
    validate_json_size,
)

DOMAIN_EVENT_SCHEMA_VERSION: Literal["domain-event.v1"] = "domain-event.v1"
MAX_EVENT_PAYLOAD_BYTES = 16_000


class EventActorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    AGENT = "agent"


class EventActorV1(ContractV1Model):
    type: EventActorType
    id: Identifier


class DomainEventV1(ContractV1Model):
    schema_version: Literal["domain-event.v1"] = DOMAIN_EVENT_SCHEMA_VERSION
    sequence_no: int = Field(ge=1)
    event_id: Identifier
    event_type: Annotated[
        str,
        Field(
            min_length=3,
            max_length=120,
            pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$",
        ),
    ]
    aggregate_type: Annotated[str, Field(min_length=1, max_length=80)]
    aggregate_id: Identifier
    occurred_at: AwareDatetime
    actor: EventActorV1
    correlation_id: Identifier
    causation_id: Identifier
    payload: dict[Annotated[str, Field(min_length=1, max_length=80)], JsonValue] = Field(
        default_factory=dict, max_length=50
    )

    @model_validator(mode="after")
    def validate_payload_size(self) -> "DomainEventV1":
        validate_json_size(self.payload, maximum=MAX_EVENT_PAYLOAD_BYTES)
        return self


def validate_event_sequence(events: list[DomainEventV1]) -> None:
    if not events:
        raise ValueError("event sequence cannot be empty")
    correlation_id = events[0].correlation_id
    aggregate = (events[0].aggregate_type, events[0].aggregate_id)
    seen_ids: set[str] = set()
    for index, event in enumerate(events, start=1):
        if event.sequence_no != index:
            raise ValueError("event sequenceNo values must be contiguous from 1")
        if event.event_id in seen_ids:
            raise ValueError("eventId values must be unique")
        if event.correlation_id != correlation_id:
            raise ValueError("event sequence must share correlationId")
        if (event.aggregate_type, event.aggregate_id) != aggregate:
            raise ValueError("event sequence must share aggregate identity")
        if index > 1 and event.causation_id != events[index - 2].event_id:
            raise ValueError("event causationId must reference the previous event")
        seen_ids.add(event.event_id)

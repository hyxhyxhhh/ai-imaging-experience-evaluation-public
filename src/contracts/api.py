"""HTTP request and response envelopes."""

from typing import Annotated, Any

from pydantic import Field

from contracts.base import CamelModel
from contracts.business import BusinessResultSnapshot
from contracts.models import Conversation, Message, PublicEvent
from contracts.orchestration import ControlledPageContext


class ErrorBody(CamelModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    retryable: bool = False
    request_id: str


class ErrorResponse(CamelModel):
    error: ErrorBody


class HealthResponse(CamelModel):
    request_id: str
    status: str
    environment: str
    demo_mode: bool
    provider: str
    knowledge_version: str
    knowledge_status: str
    persistence: str


class DemoUser(CamelModel):
    id: str
    display_name: str
    roles: list[str]


class MeResponse(CamelModel):
    request_id: str
    user: DemoUser
    demo_mode: bool
    limitations: list[str]


class CreateConversationRequest(CamelModel):
    title: Annotated[str, Field(min_length=1, max_length=120)] = "Demo 会话"


class SendMessageRequest(CamelModel):
    content: Annotated[str, Field(min_length=1, max_length=4000)]
    page_context: ControlledPageContext | None = None


class CreateConversationResponse(CamelModel):
    request_id: str
    conversation: Conversation


class ConversationResponse(CamelModel):
    request_id: str
    conversation: Conversation


class ConversationListResponse(CamelModel):
    request_id: str
    items: list[Conversation]
    next_cursor: str | None = None
    has_more: bool = False


class MessageListResponse(CamelModel):
    request_id: str
    items: list[Message]
    next_cursor: str | None = None
    has_more: bool = False


class EventListResponse(CamelModel):
    request_id: str
    items: list[PublicEvent]


class MessageSubmissionResponse(CamelModel):
    request_id: str
    user_message: Message
    assistant_message: Message
    events: list[PublicEvent]


class BusinessResultResponse(CamelModel):
    request_id: str
    result: BusinessResultSnapshot

"""Conversation repository boundary and Demo in-memory implementation."""

from datetime import UTC, datetime
from threading import RLock
from typing import Protocol
from uuid import uuid4

from contracts.models import (
    AssistantMessageContent,
    Conversation,
    Message,
    MessageRole,
    PublicEvent,
)
from imaging_domain.errors import DomainError


class ConversationRepository(Protocol):
    def create_conversation(self, *, owner_user_id: str, title: str) -> Conversation: ...

    def list_conversations(self, *, owner_user_id: str) -> list[Conversation]: ...

    def get_conversation(self, *, conversation_id: str, owner_user_id: str) -> Conversation: ...

    def add_message(self, message: Message) -> None: ...

    def list_messages(self, *, conversation_id: str, owner_user_id: str) -> list[Message]: ...

    def get_latest_provider_conversation_id(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        provider_name: str,
    ) -> str | None: ...

    def add_event(self, event: PublicEvent) -> None: ...

    def list_events(self, *, conversation_id: str, owner_user_id: str) -> list[PublicEvent]: ...


class InMemoryConversationRepository:
    """Process-local Demo repository. Restarting the API clears all records."""

    def __init__(self) -> None:
        self._conversations: dict[str, Conversation] = {}
        self._messages: dict[str, list[Message]] = {}
        self._events: dict[str, list[PublicEvent]] = {}
        self._lock = RLock()

    def create_conversation(self, *, owner_user_id: str, title: str) -> Conversation:
        now = datetime.now(UTC)
        conversation = Conversation(
            id=f"demo-conv-{uuid4().hex}",
            owner_user_id=owner_user_id,
            title=title,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._conversations[conversation.id] = conversation
            self._messages[conversation.id] = []
            self._events[conversation.id] = []
        return conversation

    def list_conversations(self, *, owner_user_id: str) -> list[Conversation]:
        with self._lock:
            items = [
                item for item in self._conversations.values() if item.owner_user_id == owner_user_id
            ]
        return sorted(items, key=lambda item: item.updated_at, reverse=True)

    def get_conversation(self, *, conversation_id: str, owner_user_id: str) -> Conversation:
        with self._lock:
            conversation = self._conversations.get(conversation_id)
        if conversation is None or conversation.owner_user_id != owner_user_id:
            raise DomainError(
                code="CONVERSATION_NOT_FOUND",
                message="会话不存在或不可访问。",
                status_code=404,
            )
        return conversation

    def add_message(self, message: Message) -> None:
        with self._lock:
            if message.conversation_id not in self._conversations:
                raise DomainError(
                    code="CONVERSATION_NOT_FOUND",
                    message="会话不存在或不可访问。",
                    status_code=404,
                )
            self._messages[message.conversation_id].append(message)
            conversation = self._conversations[message.conversation_id]
            self._conversations[message.conversation_id] = conversation.model_copy(
                update={"updated_at": message.created_at}
            )

    def list_messages(self, *, conversation_id: str, owner_user_id: str) -> list[Message]:
        self.get_conversation(conversation_id=conversation_id, owner_user_id=owner_user_id)
        with self._lock:
            return list(self._messages[conversation_id])

    def get_latest_provider_conversation_id(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        provider_name: str,
    ) -> str | None:
        messages = self.list_messages(
            conversation_id=conversation_id,
            owner_user_id=owner_user_id,
        )
        for message in reversed(messages):
            if (
                message.role is MessageRole.ASSISTANT
                and isinstance(message.content, AssistantMessageContent)
                and message.content.answer.provider == provider_name
                and message.content.answer.provider_conversation_id is not None
            ):
                return message.content.answer.provider_conversation_id
        return None

    def add_event(self, event: PublicEvent) -> None:
        with self._lock:
            if event.conversation_id not in self._events:
                raise DomainError(
                    code="CONVERSATION_NOT_FOUND",
                    message="会话不存在或不可访问。",
                    status_code=404,
                )
            self._events[event.conversation_id].append(event)

    def list_events(self, *, conversation_id: str, owner_user_id: str) -> list[PublicEvent]:
        self.get_conversation(conversation_id=conversation_id, owner_user_id=owner_user_id)
        with self._lock:
            return list(self._events[conversation_id])

    def clear(self) -> None:
        """Test helper; never exposed as an API command."""
        with self._lock:
            self._conversations.clear()
            self._messages.clear()
            self._events.clear()

"""Request correlation helpers without sensitive payload logging."""

from observability.request_context import new_request_id

__all__ = ["new_request_id"]

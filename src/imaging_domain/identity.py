"""Opaque provider identity derivation."""

import hashlib
import hmac


def derive_provider_user(*, conversation_id: str, secret: str) -> str:
    if len(secret) < 16:
        raise ValueError("Provider user secret must contain at least 16 characters")
    digest = hmac.new(
        secret.encode("utf-8"),
        conversation_id.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    return f"dify-user-{digest}"

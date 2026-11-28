"""Explicit, immutable business and actor context for a single SANA operation."""
from __future__ import annotations
from dataclasses import dataclass
from uuid import UUID

class BusinessContextError(ValueError):
    """The operation is missing a valid business scope."""

@dataclass(frozen=True)
class BusinessContext:
    business_instance_id: UUID
    actor_user_id: UUID | None = None
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.business_instance_id, UUID):
            raise BusinessContextError("A valid business instance ID is required.")
        if self.actor_user_id is not None and not isinstance(self.actor_user_id, UUID):
            raise BusinessContextError("Actor user ID must be a UUID.")
        if self.request_id is not None:
            value = self.request_id.strip()
            if not value or len(value) > 120:
                raise BusinessContextError("Request ID must contain 1–120 characters.")
            object.__setattr__(self, "request_id", value)

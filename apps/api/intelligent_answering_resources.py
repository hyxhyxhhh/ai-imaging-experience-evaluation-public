"""Application-owned resources for the TASK-011D advisor runtime."""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal, Self

from database.intelligent_answering_repository import (
    ConfirmedResultCollectionStore,
    InMemoryConfirmedResultCollectionStore,
)
from imaging_domain.intelligent_answering import (
    InMemoryAdvisoryPreparationStore,
    InMemoryAdvisoryTurnStore,
)

MEMORY_SINGLE_WORKER: Final = "memory_single_worker"
_DIRECT_WORKER_ENVIRONMENT_NAMES: Final = (
    "WEB_CONCURRENCY",
    "UVICORN_WORKERS",
)
_SINGLE_WORKER_REQUIRED: Final = "ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED"


class AdvisorResourceConfigurationError(ValueError):
    """Fixed-code deployment error without environment values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AdvisorApplicationResources:
    """Resources shared by every advisor gateway inside one application instance."""

    collection_store_mode: Literal["memory_single_worker"]
    confirmed_result_collection_store: ConfirmedResultCollectionStore
    turn_store: InMemoryAdvisoryTurnStore
    preparation_store: InMemoryAdvisoryPreparationStore

    @classmethod
    def memory_single_worker(
        cls,
        *,
        worker_count: int = 1,
        environment: Mapping[str, str] | None = None,
        max_collections: int = 256,
        max_items_per_collection: int = 10_000,
        ttl_seconds: int = 900,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> Self:
        """Build one bounded process-local store after enforcing its deployment gate."""

        validate_memory_single_worker_deployment(
            worker_count=worker_count,
            environment=environment,
        )
        return cls(
            collection_store_mode=MEMORY_SINGLE_WORKER,
            confirmed_result_collection_store=InMemoryConfirmedResultCollectionStore(
                max_collections=max_collections,
                max_items_per_collection=max_items_per_collection,
                ttl_seconds=ttl_seconds,
                monotonic_clock=monotonic_clock,
            ),
            turn_store=InMemoryAdvisoryTurnStore(
                max_entries=max_collections,
                ttl_seconds=ttl_seconds,
                monotonic_clock=monotonic_clock,
            ),
            preparation_store=InMemoryAdvisoryPreparationStore(
                max_entries=max_collections,
                ttl_seconds=ttl_seconds,
                monotonic_clock=monotonic_clock,
            ),
        )


def validate_memory_single_worker_deployment(
    *,
    worker_count: int,
    environment: Mapping[str, str] | None = None,
) -> None:
    """Reject process-local collection storage under any declared concurrency."""

    if not isinstance(worker_count, int) or isinstance(worker_count, bool) or worker_count != 1:
        raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED)
    resolved_environment = os.environ if environment is None else environment
    for name in _DIRECT_WORKER_ENVIRONMENT_NAMES:
        raw = resolved_environment.get(name)
        if raw is not None and _worker_count(raw) != 1:
            raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED)
    gunicorn_args = resolved_environment.get("GUNICORN_CMD_ARGS")
    if gunicorn_args is not None:
        for declared_count in _gunicorn_worker_counts(gunicorn_args):
            if declared_count != 1:
                raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED)


def _worker_count(raw: str) -> int:
    try:
        value = int(raw.strip())
    except ValueError:
        raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED) from None
    if value < 1:
        raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED)
    return value


def _gunicorn_worker_counts(raw: str) -> tuple[int, ...]:
    try:
        tokens = shlex.split(raw)
    except ValueError:
        raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED) from None
    counts: list[int] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in {"-w", "--workers"}:
            index += 1
            if index >= len(tokens):
                raise AdvisorResourceConfigurationError(_SINGLE_WORKER_REQUIRED)
            counts.append(_worker_count(tokens[index]))
        elif token.startswith("--workers="):
            counts.append(_worker_count(token.partition("=")[2]))
        elif token.startswith("-w") and not token.startswith("--") and len(token) > 2:
            counts.append(_worker_count(token[2:]))
        index += 1
    return tuple(counts)

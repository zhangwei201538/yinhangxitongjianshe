"""Durable domain-event outbox, leases, consumer offsets and dead letters (D-88).

The database is the only source of truth.  Importing this package never starts a
worker, an in-process queue or a background notifier.
"""

from backend.domain_events.models import (
    DomainEventConsumerOffset,
    DomainEventDeadLetter,
    DomainEventDelivery,
    DomainEventOutbox,
)
from backend.domain_events.service import (
    AmbiguousSideEffect,
    DeadLetterAlreadyResolvedError,
    DeadLetterNotFoundError,
    DeliveryConflictError,
    DomainEventConflictError,
    DomainEventError,
    DomainEventNotFoundError,
    EventAlreadyProcessedError,
    InvalidDomainEventError,
    LeaseLostError,
    ProcessResult,
    TransientError,
    UnknownResolutionRequiredError,
    claim_next_event,
    enqueue_domain_event,
    fail_event,
    mark_event_processed,
    process_pending_events,
    redrive_dead_letter,
)

__all__ = [
    "AmbiguousSideEffect",
    "DeadLetterAlreadyResolvedError",
    "DeadLetterNotFoundError",
    "DeliveryConflictError",
    "DomainEventConflictError",
    "DomainEventConsumerOffset",
    "DomainEventDeadLetter",
    "DomainEventDelivery",
    "DomainEventError",
    "DomainEventNotFoundError",
    "DomainEventOutbox",
    "EventAlreadyProcessedError",
    "InvalidDomainEventError",
    "LeaseLostError",
    "ProcessResult",
    "TransientError",
    "UnknownResolutionRequiredError",
    "claim_next_event",
    "enqueue_domain_event",
    "fail_event",
    "mark_event_processed",
    "process_pending_events",
    "redrive_dead_letter",
]

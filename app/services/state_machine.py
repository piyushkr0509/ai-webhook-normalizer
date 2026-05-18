from datetime import datetime

from sqlalchemy.orm import Session

from app import models
from app.schemas import NormalizedEventPayload


SHIPMENT_RANKS = {
    "PICKED_UP": 10,
    "IN_TRANSIT": 20,
    "OUT_FOR_DELIVERY": 30,
    "DELIVERED": 40,
}

INVOICE_RANKS = {
    "ISSUED": 10,
    "PAID": 20,
    "VOIDED": 90,
    "REFUNDED": 100,
}

TERMINAL_STATES = {"DELIVERED", "VOIDED", "REFUNDED"}


def rank_for(event_type: str, state: str) -> int:
    ranks = SHIPMENT_RANKS if event_type == "SHIPMENT" else INVOICE_RANKS
    return ranks[state]


def should_accept_current(
    entity: models.Entity,
    incoming_state: str,
    incoming_rank: int,
    incoming_occurred_at: datetime | None,
) -> tuple[bool, str]:
    if entity.current_state in TERMINAL_STATES and incoming_rank < entity.current_state_rank:
        return False, f"ignored lower-rank event after terminal state {entity.current_state}"

    if incoming_rank > entity.current_state_rank:
        return True, "accepted higher-rank state"

    if incoming_rank < entity.current_state_rank:
        return False, "ignored lower-rank out-of-order event"

    if incoming_occurred_at and entity.last_event_occurred_at:
        if incoming_occurred_at >= entity.last_event_occurred_at:
            return True, "accepted same-rank event with newer or equal occurred_at"
        return False, "ignored same-rank event with older occurred_at"

    if incoming_occurred_at and not entity.last_event_occurred_at:
        return True, "accepted same-rank event because current has no occurred_at"

    return True, "accepted same-rank event without timestamp tie-breaker"


def apply_event_to_entity(
    db: Session,
    normalized_model: models.NormalizedEvent,
    event: NormalizedEventPayload,
    entity_key: str,
) -> models.Entity:
    if event.event_type not in {"SHIPMENT", "INVOICE"} or event.canonical_state is None:
        raise ValueError("state machine only accepts shipment or invoice events with canonical_state")

    state_rank = rank_for(event.event_type, event.canonical_state)
    entity = db.query(models.Entity).filter(models.Entity.entity_key == entity_key).one_or_none()

    if entity is None:
        entity = models.Entity(
            entity_type=event.event_type,
            entity_key=entity_key,
            current_state=event.canonical_state,
            current_state_rank=state_rank,
            last_event_occurred_at=event.occurred_at,
        )
        db.add(entity)
        db.flush()
        accepted = True
        reason = "created entity from first normalized event"
    else:
        accepted, reason = should_accept_current(entity, event.canonical_state, state_rank, event.occurred_at)
        if accepted:
            entity.current_state = event.canonical_state
            entity.current_state_rank = state_rank
            entity.last_event_occurred_at = event.occurred_at or entity.last_event_occurred_at

    db.add(
        models.EntityStateHistory(
            entity_id=entity.id,
            normalized_event_id=normalized_model.id,
            state=event.canonical_state,
            state_rank=state_rank,
            occurred_at=event.occurred_at,
            accepted_as_current=accepted,
            reason=reason,
        )
    )
    return entity

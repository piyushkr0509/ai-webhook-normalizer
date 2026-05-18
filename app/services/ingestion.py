import json
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.services.idempotency import build_idempotency_key, canonical_json, infer_source, payload_hash


def ingest_payload(db: Session, payload: dict[str, Any], source_hint: str | None = None) -> tuple[models.RawWebhookEvent, bool]:
    inferred_source = infer_source(payload, source_hint)
    digest = payload_hash(payload)
    key = build_idempotency_key(payload, inferred_source, digest)

    raw_event = models.RawWebhookEvent(
        source_hint=inferred_source,
        payload_json=canonical_json(payload),
        payload_hash=digest,
        idempotency_key=key,
        processing_status=models.ProcessingStatus.RECEIVED,
    )
    db.add(raw_event)
    try:
        db.commit()
        db.refresh(raw_event)
        return raw_event, False
    except IntegrityError:
        db.rollback()
        existing = db.query(models.RawWebhookEvent).filter(models.RawWebhookEvent.idempotency_key == key).one()
        return existing, True


def raw_payload(raw_event: models.RawWebhookEvent) -> dict[str, Any]:
    return json.loads(raw_event.payload_json)

import json
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal
from app.normalizer.base import Normalizer
from app.normalizer.llm import build_normalizer
from app.schemas import NormalizedEventPayload
from app.services.state_machine import apply_event_to_entity


def build_entity_key(event: NormalizedEventPayload) -> str | None:
    if event.event_type == "SHIPMENT" and event.shipment:
        shipment = event.shipment
        doc = shipment.document_number
        container = shipment.container_number
        if doc and container:
            return f"SHIPMENT:{doc}:{container}".upper()
        fallback_doc = event.entity_key_components.get("master_bl") or event.entity_key_components.get("house_bl") or doc
        if fallback_doc and container:
            return f"SHIPMENT:{fallback_doc}:{container}".upper()
        if shipment.carrier and container and fallback_doc:
            return f"SHIPMENT:{shipment.carrier}:{container}:{fallback_doc}".upper()
        if container:
            return f"SHIPMENT:{shipment.carrier or event.source or 'UNKNOWN'}:{container}".upper()

    if event.event_type == "INVOICE" and event.invoice:
        invoice = event.invoice
        if invoice.invoice_ref:
            return f"INVOICE:{invoice.invoice_ref}".upper()
        if invoice.linked_bl and invoice.amount_decimal is not None:
            return f"INVOICE:{event.source or invoice.carrier or 'UNKNOWN'}:{invoice.linked_bl}:{invoice.amount_decimal}".upper()

    return None


async def process_raw_event(raw_event_id: int, normalizer: Normalizer | None = None) -> None:
    db = SessionLocal()
    try:
        await process_raw_event_with_session(db, raw_event_id, normalizer or build_normalizer())
    finally:
        db.close()


async def process_raw_event_with_session(db: Session, raw_event_id: int, normalizer: Normalizer) -> None:
    raw_event = db.get(models.RawWebhookEvent, raw_event_id)
    if raw_event is None:
        return
    if raw_event.processing_status in {models.ProcessingStatus.PROCESSED, models.ProcessingStatus.UNCLASSIFIED}:
        return

    raw_event.processing_status = models.ProcessingStatus.PROCESSING
    raw_event.error_message = None
    db.commit()

    try:
        payload: dict[str, Any] = json.loads(raw_event.payload_json)
        normalized = await normalizer.normalize(payload, raw_event.source_hint)
        entity_key = build_entity_key(normalized)

        normalized_model = models.NormalizedEvent(
            raw_event_id=raw_event.id,
            event_type=normalized.event_type,
            entity_key=entity_key,
            canonical_state=normalized.canonical_state,
            occurred_at=normalized.occurred_at,
            confidence=normalized.confidence,
            vendor_event_id=normalized.vendor_event_id,
            normalized_json=normalized.model_dump_json(),
        )
        db.add(normalized_model)
        db.flush()

        if normalized.event_type == "UNCLASSIFIED":
            raw_event.processing_status = models.ProcessingStatus.UNCLASSIFIED
        else:
            if entity_key is None:
                raise ValueError("classified event did not produce an entity key")
            apply_event_to_entity(db, normalized_model, normalized, entity_key)
            raw_event.processing_status = models.ProcessingStatus.PROCESSED

        raw_event.normalized_event_id = normalized_model.id
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raw_event = db.get(models.RawWebhookEvent, raw_event_id)
        if raw_event:
            raw_event.processing_status = models.ProcessingStatus.FAILED
            raw_event.error_message = f"integrity error while processing: {exc.orig}"
            db.commit()
    except Exception as exc:
        db.rollback()
        raw_event = db.get(models.RawWebhookEvent, raw_event_id)
        if raw_event:
            raw_event.processing_status = models.ProcessingStatus.FAILED
            raw_event.error_message = str(exc)
            db.commit()

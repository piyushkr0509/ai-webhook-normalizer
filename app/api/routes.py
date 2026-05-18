import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from json import JSONDecodeError
from sqlalchemy.orm import Session

from app import models
from app.db import get_db
from app.schemas import EntityHistoryRead, EntityRead, NormalizedEventRead, RawEventRead, WebhookAccepted
from app.services.ingestion import ingest_payload, raw_payload
from app.services.processing import process_raw_event


router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/webhooks/vendor", response_model=WebhookAccepted, status_code=status.HTTP_202_ACCEPTED)
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    x_webhook_source: str | None = Header(default=None),
) -> WebhookAccepted:
    try:
        payload = await request.json()
    except JSONDecodeError:
        raise HTTPException(status_code=400, detail="Malformed JSON payload") from None

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object")

    raw_event, duplicate = ingest_payload(db, payload, x_webhook_source)
    if not duplicate:
        background_tasks.add_task(process_raw_event, raw_event.id)

    return WebhookAccepted(
        accepted=True,
        duplicate=duplicate,
        raw_event_id=raw_event.id,
        processing_status=raw_event.processing_status,
    )


@router.post("/admin/replay/{raw_event_id}", status_code=status.HTTP_202_ACCEPTED)
async def replay(raw_event_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)) -> dict[str, Any]:
    raw_event = db.get(models.RawWebhookEvent, raw_event_id)
    if raw_event is None:
        raise HTTPException(status_code=404, detail="raw event not found")

    raw_event.processing_status = models.ProcessingStatus.RECEIVED
    raw_event.error_message = None
    db.commit()
    background_tasks.add_task(process_raw_event, raw_event.id)
    return {"accepted": True, "raw_event_id": raw_event.id}


@router.get("/events", response_model=list[RawEventRead])
def list_events(db: Session = Depends(get_db)) -> list[RawEventRead]:
    events = db.query(models.RawWebhookEvent).order_by(models.RawWebhookEvent.id.desc()).all()
    return [_raw_event_read(event) for event in events]


@router.get("/events/{event_id}", response_model=RawEventRead)
def get_event(event_id: int, db: Session = Depends(get_db)) -> RawEventRead:
    event = db.get(models.RawWebhookEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="raw event not found")
    return _raw_event_read(event)


@router.get("/normalized-events", response_model=list[NormalizedEventRead])
def list_normalized_events(db: Session = Depends(get_db)) -> list[NormalizedEventRead]:
    events = db.query(models.NormalizedEvent).order_by(models.NormalizedEvent.id.desc()).all()
    return [_normalized_event_read(event) for event in events]


@router.get("/entities", response_model=list[EntityRead])
def list_entities(db: Session = Depends(get_db)) -> list[EntityRead]:
    entities = db.query(models.Entity).order_by(models.Entity.updated_at.desc()).all()
    return [_entity_read(entity) for entity in entities]


@router.get("/entities/{entity_key}", response_model=EntityRead)
def get_entity(entity_key: str, db: Session = Depends(get_db)) -> EntityRead:
    entity = db.query(models.Entity).filter(models.Entity.entity_key == entity_key.upper()).one_or_none()
    if entity is None:
        entity = db.query(models.Entity).filter(models.Entity.entity_key == entity_key).one_or_none()
    if entity is None:
        raise HTTPException(status_code=404, detail="entity not found")
    return _entity_read(entity)


def _raw_event_read(event: models.RawWebhookEvent) -> RawEventRead:
    return RawEventRead(
        id=event.id,
        received_at=event.received_at,
        source_hint=event.source_hint,
        payload_hash=event.payload_hash,
        idempotency_key=event.idempotency_key,
        processing_status=event.processing_status,
        error_message=event.error_message,
        normalized_event_id=event.normalized_event_id,
        payload=raw_payload(event),
    )


def _normalized_event_read(event: models.NormalizedEvent) -> NormalizedEventRead:
    return NormalizedEventRead(
        id=event.id,
        raw_event_id=event.raw_event_id,
        event_type=event.event_type,
        entity_key=event.entity_key,
        canonical_state=event.canonical_state,
        occurred_at=event.occurred_at,
        confidence=event.confidence,
        vendor_event_id=event.vendor_event_id,
        normalized=json.loads(event.normalized_json),
        created_at=event.created_at,
    )


def _entity_read(entity: models.Entity) -> EntityRead:
    history = [
        EntityHistoryRead(
            normalized_event_id=item.normalized_event_id,
            state=item.state,
            state_rank=item.state_rank,
            occurred_at=item.occurred_at,
            accepted_as_current=item.accepted_as_current,
            reason=item.reason,
        )
        for item in sorted(entity.history, key=lambda value: value.id)
    ]
    return EntityRead(
        id=entity.id,
        entity_type=entity.entity_type,
        entity_key=entity.entity_key,
        current_state=entity.current_state,
        current_state_rank=entity.current_state_rank,
        last_event_occurred_at=entity.last_event_occurred_at,
        created_at=entity.created_at,
        updated_at=entity.updated_at,
        history=history,
    )

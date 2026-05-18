from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProcessingStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PROCESSING = "PROCESSING"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"
    UNCLASSIFIED = "UNCLASSIFIED"


class EventType(StrEnum):
    SHIPMENT = "SHIPMENT"
    INVOICE = "INVOICE"
    UNCLASSIFIED = "UNCLASSIFIED"


class EntityType(StrEnum):
    SHIPMENT = "SHIPMENT"
    INVOICE = "INVOICE"


class RawWebhookEvent(Base):
    __tablename__ = "raw_webhook_events"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_raw_webhook_events_idempotency_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    source_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    processing_status: Mapped[str] = mapped_column(String(32), default=ProcessingStatus.RECEIVED, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class NormalizedEvent(Base):
    __tablename__ = "normalized_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    raw_event_id: Mapped[int] = mapped_column(ForeignKey("raw_webhook_events.id"), nullable=False, unique=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_key: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    canonical_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    vendor_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    normalized_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Entity(Base):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("entity_key", name="uq_entities_entity_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    current_state: Mapped[str] = mapped_column(String(64), nullable=False)
    current_state_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    last_event_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    history: Mapped[list["EntityStateHistory"]] = relationship(back_populates="entity")


class EntityStateHistory(Base):
    __tablename__ = "entity_state_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"), nullable=False)
    normalized_event_id: Mapped[int] = mapped_column(ForeignKey("normalized_events.id"), nullable=False)
    state: Mapped[str] = mapped_column(String(64), nullable=False)
    state_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_as_current: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)

    entity: Mapped[Entity] = relationship(back_populates="history")

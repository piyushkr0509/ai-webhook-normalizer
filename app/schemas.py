from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


EventTypeLiteral = Literal["SHIPMENT", "INVOICE", "UNCLASSIFIED"]
EntityTypeLiteral = Literal["SHIPMENT", "INVOICE"]
ShipmentStateLiteral = Literal["PICKED_UP", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED"]
InvoiceStateLiteral = Literal["ISSUED", "PAID", "VOIDED", "REFUNDED"]
CanonicalStateLiteral = ShipmentStateLiteral | InvoiceStateLiteral


class ShipmentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    carrier: str | None = None
    carrier_scac: str | None = None
    document_type: str | None = None
    document_number: str | None = None
    container_number: str | None = None
    vessel_name: str | None = None
    voyage: str | None = None
    location_code: str | None = None
    location_name: str | None = None
    shipper_ref: str | None = None
    consignee: str | None = None


class InvoiceLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    amount: float | None = None
    currency: str | None = None


class InvoicePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_ref: str | None = None
    carrier: str | None = None
    linked_bl: str | None = None
    amount: str | None = None
    currency: str | None = None
    amount_decimal: float | None = None
    issued_at: datetime | None = None
    due_at: datetime | None = None
    settled_at: datetime | None = None
    remitter: str | None = None
    line_items: list[InvoiceLineItem] = Field(default_factory=list)


class NormalizedEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: EventTypeLiteral
    canonical_state: CanonicalStateLiteral | None = None
    entity_type: EntityTypeLiteral | None = None
    entity_key_components: dict[str, str | None] = Field(default_factory=dict)
    vendor_event_id: str | None = None
    occurred_at: datetime | None = None
    source: str | None = None
    confidence: float = Field(ge=0, le=1)
    reasoning_summary: str
    shipment: ShipmentPayload | None = None
    invoice: InvoicePayload | None = None
    unclassified_reason: str | None = None

    @field_validator("canonical_state")
    @classmethod
    def state_required_for_entity_events(cls, value: str | None, info: Any) -> str | None:
        event_type = info.data.get("event_type")
        if event_type in {"SHIPMENT", "INVOICE"} and value is None:
            raise ValueError("canonical_state is required for shipment and invoice events")
        return value


class WebhookAccepted(BaseModel):
    accepted: bool
    duplicate: bool
    raw_event_id: int
    processing_status: str


class RawEventRead(BaseModel):
    id: int
    received_at: datetime
    source_hint: str | None
    payload_hash: str
    idempotency_key: str
    processing_status: str
    error_message: str | None
    normalized_event_id: int | None
    payload: dict[str, Any]


class NormalizedEventRead(BaseModel):
    id: int
    raw_event_id: int
    event_type: str
    entity_key: str | None
    canonical_state: str | None
    occurred_at: datetime | None
    confidence: float
    vendor_event_id: str | None
    normalized: dict[str, Any]
    created_at: datetime


class EntityHistoryRead(BaseModel):
    normalized_event_id: int
    state: str
    state_rank: int
    occurred_at: datetime | None
    accepted_as_current: bool
    reason: str


class EntityRead(BaseModel):
    id: int
    entity_type: str
    entity_key: str
    current_state: str
    current_state_rank: int
    last_event_occurred_at: datetime | None
    created_at: datetime
    updated_at: datetime
    history: list[EntityHistoryRead] = Field(default_factory=list)

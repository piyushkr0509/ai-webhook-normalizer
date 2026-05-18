import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.normalizer.base import Normalizer
from app.schemas import InvoiceLineItem, InvoicePayload, NormalizedEventPayload, ShipmentPayload
from app.services.idempotency import find_first, infer_source


def _deep_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(f"{key} {_deep_text(item)}" for key, item in value.items())
    if isinstance(value, list):
        return " ".join(_deep_text(item) for item in value)
    return "" if value is None else str(value)


def _find(payload: dict[str, Any], *names: str) -> str | None:
    value = find_first(payload, set(names))
    return str(value).strip() if value not in (None, "") else None


def _find_list(payload: dict[str, Any], *names: str) -> list[Any]:
    stack: list[Any] = [payload]
    normalized_names = {name.lower() for name in names}
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if key.lower() in normalized_names and isinstance(value, list):
                    return value
                stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)
    return []


def _nested_string(payload: dict[str, Any], *path: str) -> str | None:
    current: Any = payload
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return str(current).strip() if current not in (None, "") and not isinstance(current, (dict, list)) else None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    local_match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2})\s+([A-Z]{2,4})", raw)
    if local_match:
        day, month, year, hour, minute, tz_abbr = local_match.groups()
        offsets = {"WIB": timezone(timedelta(hours=7))}
        tzinfo = offsets.get(tz_abbr, timezone.utc)
        return datetime(int(year), int(month), int(day), int(hour), int(minute), tzinfo=tzinfo)
    try:
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def parse_money(value: str | int | float | None) -> tuple[str | None, float | None]:
    if value is None:
        return None, None
    raw = str(value).strip()
    currency_match = re.search(r"\b([A-Z]{3})\b|[$€£]", raw)
    symbol_map = {"$": "USD", "€": "EUR", "£": "GBP"}
    currency = None
    if currency_match:
        token = currency_match.group(0)
        currency = symbol_map.get(token, token)

    amount_match = re.search(r"[-+]?\d[\d.,]*", raw)
    if not amount_match:
        return currency, None

    number = amount_match.group(0)
    if "," in number and "." in number:
        if number.rfind(",") > number.rfind("."):
            normalized = number.replace(".", "").replace(",", ".")
        else:
            normalized = number.replace(",", "")
    elif "," in number:
        parts = number.split(",")
        normalized = number.replace(",", ".") if len(parts[-1]) in {1, 2} else number.replace(",", "")
    else:
        normalized = number

    return currency, float(Decimal(normalized))


class FallbackNormalizer(Normalizer):
    async def normalize(self, payload: dict[str, Any], source_hint: str | None = None) -> NormalizedEventPayload:
        text = _deep_text(payload).lower()
        source = source_hint or infer_source(payload)

        if self._looks_like_advisory(text):
            return NormalizedEventPayload(
                event_type="UNCLASSIFIED",
                canonical_state=None,
                entity_type=None,
                vendor_event_id=_find(payload, "event_id", "eventId", "event_msg_id", "id", "notification_id", "advisory_id"),
                occurred_at=_parse_datetime(_find(payload, "occurred_at", "occurredAt", "event_time", "timestamp", "issued_at")),
                source=source,
                confidence=0.9,
                reasoning_summary="Payload is an advisory and does not describe shipment or invoice lifecycle movement.",
                unclassified_reason="Advisory or informational notification.",
            )

        if self._looks_like_invoice(text, payload):
            return self._normalize_invoice(payload, text, source)

        if self._looks_like_shipment(text, payload):
            return self._normalize_shipment(payload, text, source)

        return NormalizedEventPayload(
            event_type="UNCLASSIFIED",
            source=source,
            vendor_event_id=_find(payload, "event_id", "eventId", "event_msg_id", "id", "notification_id", "advisory_id"),
            occurred_at=_parse_datetime(_find(payload, "occurred_at", "occurredAt", "event_time", "timestamp", "issued_at")),
            confidence=0.45,
            reasoning_summary="Payload did not contain enough shipment or invoice signals.",
            unclassified_reason="Unsupported or ambiguous payload.",
        )

    def _looks_like_advisory(self, text: str) -> bool:
        return any(term in text for term in ["advisory", "weather", "marine traffic", "port congestion"]) and not any(
            term in text for term in ["delivered", "cargo released", "invoice", "paid", "settled"]
        )

    def _looks_like_invoice(self, text: str, payload: dict[str, Any]) -> bool:
        return (
            "invoice" in text
            or _find(payload, "invoice_ref", "invoiceRef", "invoice_number", "invoiceNumber", "doc_ref", "docRef") is not None
            or ("settled" in text and _find(payload, "amount", "total", "total_amount", "invoice_amount") is not None)
        )

    def _looks_like_shipment(self, text: str, payload: dict[str, Any]) -> bool:
        shipment_words = ["container", "vessel", "bill of lading", "bl", "gate", "departed", "cargo released", "delivered"]
        return any(word in text for word in shipment_words) or _find(payload, "container", "container_no", "container_number") is not None

    def _normalize_shipment(self, payload: dict[str, Any], text: str, source: str | None) -> NormalizedEventPayload:
        state = "IN_TRANSIT"
        if any(
            term in text
            for term in [
                "gate in",
                "gate-in",
                "picked up",
                "pickup",
                "empty released",
                "empty container released",
                "full container received",
                "received at origin terminal",
            ]
        ):
            state = "PICKED_UP"
        if any(term in text for term in ["out for delivery", "last mile"]):
            state = "OUT_FOR_DELIVERY"
        if any(term in text for term in ["cargo released", "delivered", "proof of delivery"]):
            state = "DELIVERED"

        document_type = _nested_string(payload, "transport_doc", "type") or _find(payload, "document_type", "documentType", "doc_type")
        document_number = (
            _nested_string(payload, "transport_doc", "number")
            or _find(payload, "document_number", "documentNumber", "master_bl", "house_bl", "bl", "bill_of_lading")
        )
        container_number = (
            _nested_string(payload, "container", "container_no")
            or _nested_string(payload, "container", "number")
            or _find(payload, "container_number", "container_no", "container", "equipment_id")
        )
        shipment = ShipmentPayload(
            carrier=_find(payload, "carrier", "shipping_line", "shippingLine") or source,
            carrier_scac=_find(payload, "carrier_scac", "scac"),
            document_type=document_type,
            document_number=document_number,
            container_number=container_number,
            vessel_name=_nested_string(payload, "vessel", "name") or _find(payload, "vessel_name", "vessel"),
            voyage=_nested_string(payload, "vessel", "voyage") or _find(payload, "voyage", "voyage_no"),
            location_code=_find(payload, "location_code", "locode", "unlocode"),
            location_name=_find(payload, "location_name", "location", "port"),
            shipper_ref=_find(payload, "shipper_ref", "shipperReference"),
            consignee=_find(payload, "consignee"),
        )
        components = {
            "document_type": shipment.document_type,
            "document_number": shipment.document_number,
            "container_number": shipment.container_number,
            "carrier": shipment.carrier,
        }
        return NormalizedEventPayload(
            event_type="SHIPMENT",
            canonical_state=state,
            entity_type="SHIPMENT",
            entity_key_components=components,
            vendor_event_id=_find(payload, "event_id", "eventId", "event_msg_id", "id", "notification_id"),
            occurred_at=_parse_datetime(
                _find(
                    payload,
                    "occurred_at",
                    "occurredAt",
                    "event_time",
                    "timestamp",
                    "departed_at",
                    "gate_in_at",
                    "milestone_at",
                    "milestone_local_time",
                )
            ),
            source=source,
            confidence=0.88,
            reasoning_summary=f"Shipment lifecycle language mapped to {state}.",
            shipment=shipment,
        )

    def _normalize_invoice(self, payload: dict[str, Any], text: str, source: str | None) -> NormalizedEventPayload:
        state = "ISSUED"
        if any(term in text for term in ["settled in full", "paid", "payment received"]):
            state = "PAID"
        if any(term in text for term in ["voided", "cancelled", "canceled"]):
            state = "VOIDED"
        if any(term in text for term in ["refunded", "refund issued"]):
            state = "REFUNDED"

        amount_raw = _find(payload, "amount", "total", "total_amount", "invoice_amount")
        currency = _find(payload, "currency")
        parsed_currency, amount_decimal = parse_money(amount_raw)
        line_items = []
        for item in _find_list(payload, "line_items", "lineItems"):
            if not isinstance(item, dict):
                continue
            item_amount = item.get("amt") or item.get("amount")
            item_currency, item_decimal = parse_money(item_amount)
            line_items.append(
                InvoiceLineItem(
                    description=item.get("desc") or item.get("description"),
                    amount=item_decimal,
                    currency=item_currency or currency or parsed_currency,
                )
            )
        invoice = InvoicePayload(
            invoice_ref=_find(payload, "invoice_ref", "invoiceRef", "invoice_number", "invoiceNumber", "doc_ref", "docRef"),
            carrier=_find(payload, "carrier", "vendor") or source,
            linked_bl=_find(payload, "linked_bl", "linkedBL", "master_bl", "house_bl", "bl", "bill_of_lading"),
            amount=amount_raw,
            currency=currency or parsed_currency,
            amount_decimal=amount_decimal,
            issued_at=_parse_datetime(_find(payload, "issued_at", "issuedAt", "invoice_date")),
            due_at=_parse_datetime(_find(payload, "due_at", "dueAt", "due_date")),
            settled_at=_parse_datetime(_find(payload, "settled_at", "settledAt", "paid_at", "paidAt")),
            remitter=_find(payload, "remitter", "payer"),
            line_items=line_items,
        )
        occurred_at = (
            invoice.settled_at
            or invoice.issued_at
            or _parse_datetime(_find(payload, "occurred_at", "occurredAt", "event_time", "timestamp"))
        )
        return NormalizedEventPayload(
            event_type="INVOICE",
            canonical_state=state,
            entity_type="INVOICE",
            entity_key_components={
                "invoice_ref": invoice.invoice_ref,
                "linked_bl": invoice.linked_bl,
                "amount": str(invoice.amount_decimal) if invoice.amount_decimal is not None else None,
                "source": source,
            },
            vendor_event_id=_find(payload, "event_id", "eventId", "event_msg_id", "id", "notification_id", "invoice_event_id"),
            occurred_at=occurred_at,
            source=source,
            confidence=0.9,
            reasoning_summary=f"Invoice lifecycle language mapped to {state}.",
            invoice=invoice,
        )

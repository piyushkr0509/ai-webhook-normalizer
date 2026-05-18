import hashlib
import json
from typing import Any


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def deep_get(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    current: Any = payload
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def find_first(payload: dict[str, Any], names: set[str]) -> Any:
    stack: list[Any] = [payload]
    normalized_names = {name.lower() for name in names}
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if key.lower() in normalized_names and value not in (None, "") and not isinstance(value, (dict, list)):
                    return value
                stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)
    return None


def infer_source(payload: dict[str, Any], header_source: str | None = None) -> str | None:
    source = header_source or find_first(payload, {"source", "vendor", "carrier", "provider"})
    return str(source).strip() if source else None


def build_idempotency_key(payload: dict[str, Any], source_hint: str | None, digest: str) -> str:
    vendor_event_id = find_first(
        payload,
        {
            "event_id",
            "eventId",
            "event_msg_id",
            "webhook_id",
            "webhookId",
            "id",
            "notification_id",
            "notificationId",
            "advisory_id",
            "invoice_event_id",
        },
    )
    if vendor_event_id:
        source = source_hint or infer_source(payload)
        return f"{source or 'unknown'}:{vendor_event_id}"
    return digest

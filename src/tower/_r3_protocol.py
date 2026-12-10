"""Tower R3 emergency message contract."""

from datetime import timezone

from src.db import Team
from src.shared.emergency_protocol import EMERGENCY_REASONS, EMERGENCY_REPORT, EMERGENCY_RESOLVED
from src.tower._request_protocol import parse_request_metadata

R3_INPUT_TYPES = (EMERGENCY_REPORT, EMERGENCY_RESOLVED)


def parse_r3_event(message):
    """Decode the Radar-to-Tower R3 emergency envelope."""
    if message.message_type not in R3_INPUT_TYPES:
        raise ValueError("Unsupported R3 message type")
    if not isinstance(message.metadata, dict):
        raise ValueError("Expected R3 emergency metadata")
    metadata = dict(message.metadata)
    # PR #41 sends an aircraft-level report without a request ID or timestamp.
    if message.message_type == EMERGENCY_REPORT and "timestamp" not in metadata:
        metadata["timestamp"] = message.created_at.replace(tzinfo=timezone.utc).isoformat()
    metadata.setdefault("request_id", None)
    parse_request_metadata(metadata)
    fields = ("request_id", "aircraft_id", "reason", "event_id")
    if metadata.keys() != set(fields + ("timestamp", "schema_version")):
        raise ValueError("R3 event has missing or unexpected fields")
    for field in fields:
        value = metadata[field]
        if field == "request_id" and value is None:
            continue
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"Invalid R3 field {field}")
    if metadata["reason"] not in EMERGENCY_REASONS:
        raise ValueError("Unknown emergency reason")
    return {**metadata, "type": message.message_type}


def send_r3_message(db, recipient, message_type, content, payload):
    """Send a version-1 Tower R3 message."""
    return db.send_message(
        Team.TOWER,
        recipient,
        content,
        message_type=message_type,
        metadata={"schema_version": 1, **payload},
    )

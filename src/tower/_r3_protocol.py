"""Tower R3 emergency message contract."""

from datetime import datetime, timezone

from src.db import Team
from src.tower._request_protocol import parse_request_metadata

R3_INPUT_TYPES = ("emergency", "emergency_resolved")
EMERGENCY_REASONS = ("hijacking", "sick_passenger")


def parse_r3_event(message):
    """Decode the Radar-to-Tower R3 emergency envelope."""
    if message.message_type not in R3_INPUT_TYPES:
        raise ValueError("Unsupported R3 message type")
    metadata = parse_request_metadata(message.metadata)
    common = ("event_id", "timestamp", "schema_version")
    fields = {
        "emergency": ("request_id", "aircraft_id", "reason"),
        "emergency_resolved": ("request_id", "aircraft_id", "reason"),
    }[message.message_type]
    if metadata.keys() != set(common + fields):
        raise ValueError("R3 event has missing or unexpected fields")
    for field in fields + ("event_id",):
        value = metadata[field]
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


def applied_timestamp():
    return datetime.now(timezone.utc).isoformat()

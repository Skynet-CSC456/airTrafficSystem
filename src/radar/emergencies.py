"""Emit Radar emergency reports and confirm Tower's priority actions."""

from datetime import datetime, timezone
from uuid import uuid4

from src.radar.tower_inbox import send_to_tower, unprocessed_tower_messages, utc_timestamp
from src.shared.emergency_protocol import (
    EMERGENCY_ACTION, EMERGENCY_FIELDS, EMERGENCY_REASONS, EMERGENCY_REPORT, EMERGENCY_RESOLVED,
)

PROCESSED_KEY = "radar:emergency_actions_processed_through"


def report_emergency(db, aircraft_id, reason):
    """Record an explicit report without opening a landing request."""
    event = {"event_id": str(uuid4()), "aircraft_id": aircraft_id, "reason": reason}
    timestamp = datetime.now(timezone.utc)
    send_to_tower(db, EMERGENCY_REPORT, f"{aircraft_id} emergency: {reason.replace('_', ' ')}",
                  event, now=timestamp)
    return {"schema_version": 1, **event, "timestamp": utc_timestamp(timestamp)}


def process_emergency_actions(db, *, now=None):
    """Echo a priority action once, allowing the inbox to defer Demo Mode work."""
    with db.transaction():
        now = now or datetime.now(timezone.utc)
        for _, _, action in unprocessed_tower_messages(db, PROCESSED_KEY, (EMERGENCY_ACTION,), now=now):
            event_id = action.get("event_id")
            aircraft_id = action.get("aircraft_id")
            request_id = action.get("request_id")
            if (type(action.get("schema_version")) is not int or action["schema_version"] != 1
                    or not isinstance(event_id, str) or not event_id
                    or not isinstance(aircraft_id, str) or not aircraft_id
                    or not (request_id is None or isinstance(request_id, str) and request_id)
                    or action.get("reason") not in EMERGENCY_REASONS):
                continue
            key = "radar:emergency_confirmed:" + event_id
            if db.get_shared_state(key) is not None:
                continue
            fields = {field: action.get(field) for field in EMERGENCY_FIELDS}
            send_to_tower(db, EMERGENCY_RESOLVED, "Emergency Resolved", fields, now=now)
            db.upsert_shared_state(key, fields, category="radar")

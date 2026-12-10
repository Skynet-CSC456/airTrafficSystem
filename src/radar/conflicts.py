"""REQ-RAD-008: signal potential conflicts to Tower continuously.

Radar detects conflicts from each aircraft's reported delay and fuel, and from a
declared emergency (REQ-TWR-013); the rules (2 hours late, 4 hours late, low
fuel, emergency) are in conflict_rules.py. All follow the same lifecycle.

While an aircraft's landing request is queued at Tower (for an emergency, while
the emergency is declared, queued or not), Radar sends a version-1
``conflict`` message for each open conflict every second until Tower sends
``conflict_priority_applied`` (REQ-TWR-010). Every repeat of one conflict carries
the same ``event_id``, so Tower applies it once. Radar then records the
conflict as resolved, confirms it to Tower, and stops sending. If Tower rejects
the conflict (``tower_r2_rejected``), Radar stops sending it too. A conflict is raised again
only after its condition clears and returns, when lateness escalates, or for a
new request.

Emergencies (REQ-TWR-013) follow the same workflow with Tower R3's message
types: ``emergency`` out, ``emergency_priority_applied`` back, then
``emergency_resolved``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from src.db import MessageDatabase
from src.radar.aircraft import EMERGENCY_TYPES, AircraftStore
from src.radar.conflict_rules import detect_conflicts
from src.radar.tower_inbox import send_to_tower, unprocessed_tower_messages

CONFLICT_TYPE = "conflict"
PRIORITY_APPLIED_TYPE = "conflict_priority_applied"
RESOLVED_TYPE = "conflict_resolved"
REJECTED_TYPE = "tower_r2_rejected"
EMERGENCY_TYPE = "emergency"
EMERGENCY_APPLIED_TYPE = "emergency_priority_applied"
EMERGENCY_RESOLVED_TYPE = "emergency_resolved"
EMERGENCY_REJECTED_TYPE = "tower_r3_rejected"
SEND_INTERVAL = timedelta(seconds=1)
# A little slack so a once-a-second background pass is never skipped for arriving a few ms early.
SEND_TOLERANCE = timedelta(milliseconds=100)
RECENT_MESSAGE_IDS = 120  # sent message IDs kept per conflict, to match Tower's rejections
REPLIES_PROCESSED_KEY = "radar:conflict_replies_processed_through"
CONFLICT_CATEGORY = "conflict"
NO_REQUEST = "no-request"  # request_id for an emergency on an aircraft with no runway request


def conflict_key(aircraft_id: str, reason: str) -> str:
    return f"conflict:{aircraft_id}:{reason}"


def _queued_landings(db: MessageDatabase) -> dict[str, str]:
    """aircraft_id -> request_id for landing requests Tower has queued (REQ-RAD-006).

    Tower only re-orders queued landing requests, so only these get conflicts.
    """
    return {
        row["payload"]["aircraft_id"]: row["payload"]["request_id"]
        for row in db.list_shared_state(category="request")
        if row["payload"].get("status") == "queued" and row["payload"].get("request_type") == "landing"
    }


def _emergency_request_id(request: dict | None) -> str | None:
    """The request an emergency is reported against; None while Tower has yet to answer one."""
    if request is None:
        return NO_REQUEST
    return None if request.get("status") == "requested" else request["request_id"]


def _forget(db: MessageDatabase, key: str) -> None:
    with db.transaction():
        db.connection.execute("DELETE FROM shared_state WHERE key = ?", (key,))


def send_conflict_signals(db: MessageDatabase, *, now: datetime | None = None) -> list[int]:
    """REQ-RAD-008: send each open conflict to Tower, at most once per second; return the message IDs.

    Conflicts whose condition no longer holds, whose aircraft is no longer
    queued (emergencies excepted, REQ-TWR-013), or that belong to an earlier request are forgotten, so they are
    raised afresh if they return. The "last sent" time is shared, so several
    Radar processes do not multiply the messages.
    """
    now = now or datetime.now(timezone.utc)
    store = AircraftStore(db)
    with db.transaction():
        queued = _queued_landings(db)
        requests = {row["payload"]["aircraft_id"]: row["payload"]
                    for row in db.list_shared_state(category="request")}
        open_conflicts = {}
        for aircraft in store.list():
            for reason in detect_conflicts(aircraft):
                request_id = (_emergency_request_id(requests.get(aircraft.id)) if reason in EMERGENCY_TYPES
                              else queued.get(aircraft.id))
                if request_id is not None:
                    open_conflicts[conflict_key(aircraft.id, reason)] = (aircraft.id, reason, request_id)
        records = {row["key"]: row["payload"] for row in db.list_shared_state(category=CONFLICT_CATEGORY)}
        for key, record in records.items():
            if key not in open_conflicts or record["request_id"] != open_conflicts[key][2]:
                _forget(db, key)
                records[key] = None

        sent = []
        for key, (aircraft_id, reason, request_id) in open_conflicts.items():
            record = records.get(key)
            if record is not None:
                if record["status"] != "active":
                    continue  # resolved or rejected: stop sending
                if now - datetime.fromisoformat(record["last_sent"]) < SEND_INTERVAL - SEND_TOLERANCE:
                    continue
            event_id = record["event_id"] if record else f"conflict-{aircraft_id}-{reason}-{uuid4().hex[:8]}"
            fields = {"event_id": event_id, "request_id": request_id, "aircraft_id": aircraft_id, "reason": reason}
            if reason in EMERGENCY_TYPES:
                message_type, label = EMERGENCY_TYPE, "Emergency"
            else:
                message_type, label, fields["emergency"] = CONFLICT_TYPE, "Conflict", False
            message_id = send_to_tower(db, message_type, f"{label}: {aircraft_id} {reason.replace('_', ' ')}",
                                       fields, now=now)
            db.upsert_shared_state(key, {
                "aircraft_id": aircraft_id,
                "request_id": request_id,
                "reason": reason,
                "event_id": event_id,
                "status": "active",
                "first_sent": record["first_sent"] if record else now.isoformat(),
                "last_sent": now.isoformat(),
                "messages_sent": (record["messages_sent"] if record else 0) + 1,
                "message_ids": ((record["message_ids"] if record else []) + [message_id])[-RECENT_MESSAGE_IDS:],
            }, category=CONFLICT_CATEGORY)
            sent.append(message_id)
        return sent


def process_conflict_resolutions(db: MessageDatabase, *, now: datetime | None = None) -> list[tuple[str, str]]:
    """REQ-RAD-008: record Tower's replies to conflicts and stop sending those conflicts.

    A priority instruction confirms the matching conflict back to Tower.
    Legacy ``conflict_resolved`` replies still stop recurring signals.
    ``tower_r2_rejected`` for one of a conflict's messages marks it rejected.
    Returns the (aircraft_id, reason) pairs newly resolved or rejected in Radar's tracking state.
    """
    with db.transaction():
        now = now or datetime.now(timezone.utc)
        records = {row["key"]: row["payload"] for row in db.list_shared_state(category=CONFLICT_CATEGORY)}
        changed = []
        for _, message_type, metadata in unprocessed_tower_messages(
                db, REPLIES_PROCESSED_KEY, (PRIORITY_APPLIED_TYPE, RESOLVED_TYPE, REJECTED_TYPE,
                                           EMERGENCY_APPLIED_TYPE, EMERGENCY_REJECTED_TYPE), now=now
        ):
            if message_type in (PRIORITY_APPLIED_TYPE, EMERGENCY_APPLIED_TYPE):
                fields = ('event_id', 'request_id', 'aircraft_id', 'reason')
                if type(metadata.get('schema_version')) is not int or metadata['schema_version'] != 1 or not all(
                    isinstance(metadata.get(field), str) and metadata[field].strip() == metadata[field]
                    and metadata[field] for field in fields
                ):
                    continue
                # A queued request can leave the queue before this reply is consumed.
                # Confirm receipt of the committed action even if tracking has ended.
                reply, content = ((EMERGENCY_RESOLVED_TYPE, 'Emergency Resolved')
                                  if message_type == EMERGENCY_APPLIED_TYPE else (RESOLVED_TYPE, 'Conflict Resolved'))
                send_to_tower(db, reply, content, {field: metadata[field] for field in fields}, now=now)
                match = next((key for key, record in records.items()
                              if record['status'] == 'active'
                              and all(record[field] == metadata[field] for field in fields)), None)
                update = {"status": "resolved", "resolved_at": now.isoformat()}
            elif message_type == RESOLVED_TYPE:
                match = next((key for key, record in records.items()
                              if record["status"] == "active" and record["event_id"] == metadata.get("event_id")), None)
                update = {"status": "resolved", "resolved_at": now.isoformat()}
            else:
                source = metadata.get("source_message_id")
                match = next((key for key, record in records.items()
                              if record["status"] == "active" and source in record.get("message_ids", [])), None)
                update = {"status": "rejected", "rejected_at": now.isoformat(), "rejection": metadata.get("reason")}
            if match is None:
                continue
            records[match] = {**records[match], **update}
            db.upsert_shared_state(match, records[match], category=CONFLICT_CATEGORY)
            changed.append((records[match]["aircraft_id"], records[match]["reason"]))
        return changed

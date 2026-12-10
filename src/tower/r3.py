"""REQ-TWR-013: Tower R3 emergency prioritization."""

from datetime import datetime, timezone

from src.db import Team
from src.tower._r3_protocol import NO_REQUEST, send_r3_message
from src.tower.r2 import TowerR2Service


class TowerR3Service(TowerR2Service):
    """Add emergency priority while preserving the R1/R2 allocator."""

    def _emergency_request_ids(self):
        return {
            row["payload"]["request_id"]
            for row in self._db.list_shared_state(category="tower_r3_emergency")
        }

    def _prioritize_emergency(self, decision, event):
        response = {
            key: event[key]
            for key in ("event_id", "request_id", "aircraft_id", "reason", "timestamp")
        }

        # Command is alerted wherever the aircraft is, queued or not.
        send_r3_message(
            self._db,
            Team.COMMAND,
            "emergency",
            "Emergency",
            {**response, "severity": 0},
        )

        emergencies = self._emergency_request_ids()
        queued = decision is not None and decision["outcome"] == "queued"
        if queued and event["request_id"] not in emergencies:
            request_ids = [
                row["request_id"]
                for row in self._requests.queued_rows(decision["airport_id"])
            ]
            # Top of the queue, behind only emergencies received earlier.
            order = [item for item in request_ids if item != event["request_id"]]
            order.insert(sum(item in emergencies for item in order), event["request_id"])
            # Preserve any non-emergency R2 advancement already recorded for this request.
            self._requests.save_order(
                order,
                event["request_id"],
                self._requests.advance_for(event["request_id"]),
            )
            self._promote(decision["airport_id"])

        applied = {
            **response,
            "timestamp": datetime.fromtimestamp(self._clock(), timezone.utc).isoformat(),
        }
        self._db.upsert_shared_state(
            "tower_r3_emergency:" + event["event_id"],
            {**applied, "active": True},
            category="tower_r3_emergency",
        )
        send_r3_message(
            self._db,
            Team.RADAR,
            "emergency_priority_applied",
            "Emergency priority applied",
            applied,
        )

    def _confirm_emergency(self, event):
        key = "tower_r3_emergency:" + event["event_id"]
        row = self._db.get_shared_state(key)
        fields = ("event_id", "request_id", "aircraft_id", "reason")
        if row is None or any(
            row["payload"][field] != event[field] for field in fields
        ):
            raise ValueError("Radar confirmation does not match a Tower emergency action")

        pending = row["payload"]
        if datetime.fromisoformat(event["timestamp"]) < datetime.fromisoformat(
            pending["timestamp"]
        ):
            raise ValueError("Radar confirmation predates the Tower emergency action")

        if pending["active"]:
            self._db.upsert_shared_state(
                key,
                {**pending, "active": False},
                category="tower_r3_emergency",
            )
            send_r3_message(
                self._db,
                Team.COMMAND,
                "emergency_resolved",
                "Emergency Resolved",
                {
                    **{field: event[field] for field in fields},
                    "timestamp": event["timestamp"],
                    "severity": 0,
                },
            )

    def apply_event(self, event):
        """Handle R3 emergencies; delegate all existing R2 events unchanged."""
        if event["type"] not in ("emergency", "emergency_resolved"):
            return super().apply_event(event)

        with self._db.transaction():
            if event["type"] == "emergency_resolved":
                self._confirm_emergency(event)
                return
            if not self._requests.record_event(event):
                return
            decision = self.get_decision(event["request_id"])
            if event["request_id"] != NO_REQUEST and (
                decision is None or decision["aircraft_id"] != event["aircraft_id"]
            ):
                raise ValueError("R3 request does not belong to this aircraft")
            self._prioritize_emergency(decision, event)

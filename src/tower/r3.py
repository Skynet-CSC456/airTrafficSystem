"""REQ-TWR-013: Tower R3 emergency prioritization."""

from datetime import datetime, timezone

from src.db import Team
from src.shared.conflict_mode import DEMO_DELAY_SECONDS, conflict_mode
from src.shared.emergency_protocol import EMERGENCY_ACTION, EMERGENCY_FIELDS, EMERGENCY_REPORT, EMERGENCY_RESOLVED
from src.tower._r3_store import PRIORITY_CATEGORY, R3RequestStore
from src.tower._r3_protocol import send_r3_message
from src.tower.r2 import TowerR2Service


class TowerR3Service(TowerR2Service):
    """Add emergency priority while preserving the R1/R2 allocator."""

    _request_store_class = R3RequestStore

    def _priority_floor(self, decision):
        return self._requests.priority_floor(decision["airport_id"], decision["aircraft_id"])

    def _save(self, row, outcome, *, runway_id=None, reason=None):
        result = super()._save(row, outcome, runway_id=runway_id, reason=reason)
        if outcome == "cleared" and row["operation"] == "landing":
            self._requests.consume_emergency_priority(row["aircraft_id"])
        return result

    def _prioritize_emergency(self, decision, event, *, message_id):
        response = {
            key: event[key] for key in (*EMERGENCY_FIELDS, "timestamp")
        }

        if decision is not None:
            response["request_id"] = decision["request_id"]

        # Alerting starts as soon as Tower receives Radar's emergency message.
        send_r3_message(
            self._db,
            Team.COMMAND,
            EMERGENCY_REPORT,
            "Emergency",
            {**response, "severity": 0},
        )

        if decision is None or decision["outcome"] == "queued":
            aircraft_id = event["aircraft_id"]
            self._db.upsert_shared_state(PRIORITY_CATEGORY + ":" + aircraft_id,
                                         {"message_id": message_id}, category=PRIORITY_CATEGORY)
        if decision is not None and decision["outcome"] == "queued":
            self._promote(decision["airport_id"])

        applied_at = self._clock()
        applied = {
            **response,
            "timestamp": datetime.fromtimestamp(applied_at, timezone.utc).isoformat(),
        }
        if conflict_mode(self._db) == "demo":
            applied["radar_ready_at"] = applied_at + DEMO_DELAY_SECONDS
        self._db.upsert_shared_state(
            "tower_r3_emergency:" + event["event_id"],
            {**applied, "active": True},
            category="tower_r3_emergency",
        )
        send_r3_message(
            self._db,
            Team.RADAR,
            EMERGENCY_ACTION,
            "Emergency priority applied",
            applied,
        )

    def _confirm_emergency(self, event):
        key = "tower_r3_emergency:" + event["event_id"]
        row = self._db.get_shared_state(key)
        fields = EMERGENCY_FIELDS
        if row is None or any(
            row["payload"][field] != event[field] for field in fields
        ):
            raise ValueError("Radar confirmation does not match a Tower emergency action")

        pending = row["payload"]
        action_time = datetime.fromisoformat(pending["timestamp"]).timestamp()
        if datetime.fromisoformat(event["timestamp"]).timestamp() < pending.get("radar_ready_at", action_time):
            raise ValueError("Radar confirmation predates the emergency processing deadline")

        if pending["active"]:
            self._db.upsert_shared_state(
                key,
                {**pending, "active": False},
                category="tower_r3_emergency",
            )
            send_r3_message(
                self._db,
                Team.COMMAND,
                EMERGENCY_RESOLVED,
                "Emergency Resolved",
                {
                    **{field: event[field] for field in fields},
                    "timestamp": event["timestamp"],
                    "severity": 0,
                },
            )

    def apply_event(self, event, *, message_id=None):
        """Handle R3 emergencies; delegate all existing R2 events unchanged."""
        if event["type"] not in (EMERGENCY_REPORT, EMERGENCY_RESOLVED):
            return super().apply_event(event)

        with self._db.transaction():
            if event["type"] == EMERGENCY_RESOLVED:
                self._confirm_emergency(event)
                return
            if not self._requests.record_event(event):
                return
            aircraft_id = event["aircraft_id"]
            track = self._aircraft.get(aircraft_id)
            if track is None or track.altitude <= 0 or track.status not in ("Airborne", "Landing"):
                raise ValueError("Emergency requires an Airborne or Landing aircraft")
            request_id = event["request_id"] or self._requests.active_request_id(aircraft_id)
            decision = self.get_decision(request_id) if request_id is not None else None
            if request_id is not None and (decision is None or decision["aircraft_id"] != aircraft_id
                                           or decision["operation"] != "landing"
                                           or decision["outcome"] not in ("queued", "cleared")):
                raise ValueError("Emergency request must belong to this aircraft's active landing")
            if type(message_id) is not int or message_id <= 0:
                raise ValueError("Emergency report requires a Tower inbox message ID")
            self._prioritize_emergency(decision, event, message_id=message_id)

"""Emergency priority layered over the persisted R2 queue."""

import json

from src.tower._r2_store import R2RequestStore

PRIORITY_CATEGORY = "tower_r3_priority"


class R3RequestStore(R2RequestStore):
    def _emergency_order(self, airport_id):
        return {
            row["aircraft_id"]: json.loads(row["payload"])["message_id"]
            for row in self._connection.execute("""SELECT r.aircraft_id, s.payload
                FROM tower_requests AS r JOIN shared_state AS s ON s.key=? || r.aircraft_id
                WHERE r.airport_id=? AND r.outcome='queued' AND r.operation='landing'""",
                (PRIORITY_CATEGORY + ":", airport_id))
        }

    def queued_rows(self, airport_id):
        order = self._emergency_order(airport_id)
        # Python's stable sort retains the R2/FIFO order for ordinary requests.
        return sorted(super().queued_rows(airport_id),
                      key=lambda row: -order.get(row["aircraft_id"], 0))

    def ordinary_queued_rows(self, airport_id):
        order = self._emergency_order(airport_id)
        return [row for row in super().queued_rows(airport_id) if row["aircraft_id"] not in order]

    def consume_emergency_priority(self, aircraft_id):
        self._connection.execute("DELETE FROM shared_state WHERE key=?",
                                 (PRIORITY_CATEGORY + ":" + aircraft_id,))

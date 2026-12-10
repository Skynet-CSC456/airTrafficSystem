"""REQ-RAD-004 and REQ-RAD-005: aircraft state storage and shared live-state updates.
REQ-RAD-006: each aircraft records the runway Tower assigned to it.
REQ-RAD-008: each aircraft can report its delay and fuel, from which Radar detects conflicts.
REQ-TWR-013: each aircraft can declare an emergency, which Radar signals to Tower the same way.

Also implements REQ-RAD-001.md, whose internal requirement ID is REQ-RAD-004.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime
import json
import math
import re

from src.db import MessageDatabase


@dataclass(frozen=True)
class AircraftState:
    id: str
    latitude: float
    longitude: float
    status: str
    altitude: float  # meters above ground
    timestamp: str  # UTC, YYYY-MM-DDTHH:MM:SS
    runway_id: str | None = None  # runway assigned by Tower, if any
    delay_hours: float | None = None  # hours behind schedule; None = not reported
    fuel_percent: float | None = None  # fuel left, 0-100; None = not reported
    emergency: bool | None = None  # declared emergency; None = not reported

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Aircraft ID must be a nonempty string")
        for name, lower, upper in (
            ("latitude", -90, 90), ("longitude", -180, 180),
            ("altitude", 0, math.inf),
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lower <= value <= upper:
                raise ValueError(f"Invalid {name}: {value!r}")
        if self.status not in ("Parked", "Departing", "Landing", "Airborne"):
            raise ValueError("Status must be Parked, Departing, Airborne, or Landing")
        if not isinstance(self.timestamp, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", self.timestamp):
            raise ValueError("Timestamp must be UTC YYYY-MM-DDTHH:MM:SS")
        datetime.strptime(self.timestamp, "%Y-%m-%dT%H:%M:%S")
        if self.runway_id is not None and (not isinstance(self.runway_id, str) or not self.runway_id.strip()):
            raise ValueError("Runway ID must be a nonempty string or None")
        for name, lower, upper in (("delay_hours", 0, math.inf), ("fuel_percent", 0, 100)):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lower <= value <= upper):
                raise ValueError(f"Invalid {name}: {value!r}")
        if self.emergency is not None:
            if type(self.emergency) not in (bool, int) or self.emergency not in (0, 1):
                raise ValueError(f"Invalid emergency: {self.emergency!r}")
            object.__setattr__(self, "emergency", bool(self.emergency))  # SQLite stores 0/1


class AircraftStore:
    """Uses the shared SQLite connection; stores only the latest aircraft state."""

    def __init__(self, db: MessageDatabase):
        self.db = db
        self.connection = db.connection
        with self.connection:
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS aircraft (
                    id TEXT PRIMARY KEY NOT NULL,
                    latitude REAL NOT NULL CHECK(latitude BETWEEN -90 AND 90),
                    longitude REAL NOT NULL CHECK(longitude BETWEEN -180 AND 180),
                    status TEXT NOT NULL CHECK(status IN ('Parked','Departing','Landing','Airborne')),
                    altitude REAL NOT NULL CHECK(altitude >= 0),
                    timestamp TEXT NOT NULL,
                    runway_id TEXT NULL,
                    delay_hours REAL NULL CHECK(delay_hours >= 0),
                    fuel_percent REAL NULL CHECK(fuel_percent BETWEEN 0 AND 100),
                    emergency INTEGER NULL CHECK(emergency IN (0,1))
                )
            """)
            # Databases created before REQ-RAD-006 / REQ-RAD-008 / REQ-TWR-013 lack these columns; add them in place.
            columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(aircraft)")}
            for column in ("runway_id TEXT NULL", "delay_hours REAL NULL", "fuel_percent REAL NULL",
                           "emergency INTEGER NULL"):
                if column.split()[0] not in columns:
                    self.connection.execute(f"ALTER TABLE aircraft ADD COLUMN {column}")
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS aircraft_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    aircraft_id TEXT NOT NULL REFERENCES aircraft(id) ON DELETE CASCADE,
                    direction TEXT NOT NULL CHECK(direction IN ('to_tower','to_aircraft')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
                    read_at TEXT
                )
            """)

    def _save_shared_state(self, state: AircraftState) -> None:
        payload = {
            'id': state.id,
            'latitude': state.latitude,
            'longitude': state.longitude,
            'status': state.status,
            'altitude': state.altitude,
            'timestamp': state.timestamp,
            'runway_id': state.runway_id,
            'delay_hours': state.delay_hours,
            'fuel_percent': state.fuel_percent,
            'emergency': state.emergency,
            'fresh': True,
        }
        self.connection.execute(
            """
            INSERT INTO shared_state (key, category, payload, updated_at)
            VALUES (?, 'aircraft', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                category = excluded.category,
                payload = excluded.payload,
                updated_at = CURRENT_TIMESTAMP
            """,
            (f'aircraft:{state.id}', json.dumps(payload)),
        )

    def create(self, state: AircraftState) -> AircraftState:
        with self.db.transaction():
            self.connection.execute(
                "INSERT INTO aircraft (id, latitude, longitude, status, altitude, timestamp, runway_id, delay_hours, fuel_percent, emergency) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(asdict(state).values()),
            )
            self._save_shared_state(state)
        return state

    def get(self, aircraft_id: str) -> AircraftState | None:
        row = self.connection.execute("SELECT * FROM aircraft WHERE id = ?", (aircraft_id,)).fetchone()
        return AircraftState(**dict(row)) if row else None

    def list(self) -> list[AircraftState]:
        return [AircraftState(**dict(row)) for row in self.connection.execute("SELECT * FROM aircraft ORDER BY id")]

    def update(self, state: AircraftState) -> bool:
        """Return False for stale/duplicate updates; unknown IDs raise KeyError.

        Position updates never change the assigned runway; use assign_runway for that.
        A delay, fuel or emergency of None means "not reported" and keeps the stored value.
        """
        with self.db.transaction():
            if self.get(state.id) is None:
                raise KeyError(state.id)
            cursor = self.connection.execute("""
                UPDATE aircraft SET latitude=?, longitude=?, status=?, altitude=?, timestamp=?,
                    delay_hours=COALESCE(?, delay_hours), fuel_percent=COALESCE(?, fuel_percent),
                    emergency=COALESCE(?, emergency)
                WHERE id=? AND timestamp < ?
            """, (state.latitude, state.longitude, state.status, state.altitude,
                  state.timestamp, state.delay_hours, state.fuel_percent,
                  state.emergency, state.id, state.timestamp))
            if cursor.rowcount == 1:
                self._save_shared_state(self.get(state.id))
        return cursor.rowcount == 1

    def assign_runway(self, aircraft_id: str, runway_id: str | None) -> AircraftState:
        """REQ-RAD-006: record the runway Tower assigned (None clears it); unknown IDs raise KeyError."""
        with self.db.transaction():
            current = self.get(aircraft_id)
            if current is None:
                raise KeyError(aircraft_id)
            updated = replace(current, runway_id=runway_id)  # validates runway_id
            self.connection.execute("UPDATE aircraft SET runway_id=? WHERE id=?", (runway_id, aircraft_id))
            self._save_shared_state(updated)
        return updated

    def delete(self, aircraft_id: str) -> bool:
        with self.db.transaction():
            cursor = self.connection.execute("DELETE FROM aircraft WHERE id=?", (aircraft_id,))
            if cursor.rowcount == 1:
                self.connection.execute("DELETE FROM shared_state WHERE key = ?", (f'aircraft:{aircraft_id}',))
        return cursor.rowcount == 1

    def send_message(self, aircraft_id: str, content: str, *, to_tower: bool) -> int:
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Message content cannot be empty")
        with self.db.transaction():
            cursor = self.connection.execute(
                "INSERT INTO aircraft_messages (aircraft_id, direction, content) VALUES (?, ?, ?)",
                (aircraft_id, "to_tower" if to_tower else "to_aircraft", content),
            )
        return int(cursor.lastrowid)

    def receive_messages(self, *, for_tower: bool, aircraft_id: str | None = None) -> list[dict]:
        """Consume unread messages; aircraft readers must provide their ID."""
        if not for_tower and not aircraft_id:
            raise ValueError("Aircraft recipient ID is required")
        query = "SELECT * FROM aircraft_messages WHERE direction=? AND read_at IS NULL"
        params = ["to_tower" if for_tower else "to_aircraft"]
        if aircraft_id is not None:
            query += " AND aircraft_id=?"
            params.append(aircraft_id)
        with self.db.transaction():
            # Lock before selecting so concurrent consumers cannot claim the same rows.
            rows = self.connection.execute(query + " ORDER BY id", params).fetchall()
            self.connection.executemany(
                "UPDATE aircraft_messages SET read_at=strftime('%Y-%m-%dT%H:%M:%S','now') WHERE id=?",
                [(row["id"],) for row in rows],
            )
        return [dict(row) for row in rows]

"""Small Tower R3 emergency-priority demonstration."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from src.db import Team, create_database
from src.radar.aircraft import AircraftState, AircraftStore
from src.tower.r3 import TowerR3Service
from src.tower.r3_worker import run_cycle


def main():
    start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    with TemporaryDirectory(prefix="tower-r3-demo-") as directory, closing(
        create_database(str(Path(directory) / "demo.db"))
    ) as db:
        tower = TowerR3Service(db, clock=lambda: start.timestamp())
        tower.airports.create_airport("DEMO", 22000, 40, -73, ["R1"])
        tower.airports.update_runway_status("DEMO", "R1", False)
        radar = AircraftStore(db)

        for name in "ABC":
            radar.create(
                AircraftState(
                    name,
                    40,
                    -73,
                    "Landing",
                    500,
                    start.strftime("%Y-%m-%dT%H:%M:%S"),
                )
            )
            tower.request_runway(name, name, "DEMO", "landing")

        def show_queue(label):
            print(
                label,
                [item["aircraft_id"] for item in tower.list_queue("DEMO")],
            )

        show_queue("Normal FIFO:")

        db.send_message(
            Team.RADAR,
            Team.TOWER,
            "Emergency",
            message_type="emergency",
            metadata={
                "schema_version": 1,
                "event_id": "emergency-C",
                "timestamp": start.isoformat(),
                "request_id": "C",
                "aircraft_id": "C",
                "reason": "hijacking",
            },
        )
        run_cycle(db, tower)
        show_queue("After C hijacking emergency:")

        command_alert = [
            message
            for message in db.receive_messages(Team.COMMAND)
            if message.message_type == "emergency"
        ][0]
        print(
            "Command alert:",
            command_alert.content,
            "severity",
            command_alert.metadata["severity"],
        )
        print("Alert is still active until Radar confirms resolution.")

        db.send_message(
            Team.RADAR,
            Team.TOWER,
            "Emergency Resolved",
            message_type="emergency_resolved",
            metadata={
                "schema_version": 1,
                "event_id": "emergency-C",
                "timestamp": (start + timedelta(seconds=1)).isoformat(),
                "request_id": "C",
                "aircraft_id": "C",
                "reason": "hijacking",
            },
        )
        run_cycle(db, tower)

        print(
            "Command resolution received:",
            any(
                message.message_type == "emergency_resolved"
                for message in db.receive_messages(Team.COMMAND)
            ),
        )


if __name__ == "__main__":
    main()

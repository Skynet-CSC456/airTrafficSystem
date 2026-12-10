"""Tower worker for the final R3 classroom simulation."""

import argparse
from contextlib import closing
from time import sleep

from src.db import Team, create_database
from src.tower._r3_protocol import R3_INPUT_TYPES, parse_r3_event, send_r3_message
from src.tower._request_protocol import R2_INPUT_TYPES, parse_r2_event, send_r2_message
from src.tower.airport import current_timestamp
from src.tower.messaging import assign_runway_to_aircraft
from src.tower.occupancy import process_requests_with_occupancy
from src.tower.r3 import TowerR3Service

def _process_messages(db, tower, limit, input_types):
    placeholders = ",".join("?" for _ in input_types)
    for _ in range(limit):
        with db.transaction():
            row = db.connection.execute(
                f"""SELECT id FROM messages AS m
                WHERE sender_team='radar' AND recipient_team='tower'
                AND message_type IN ({placeholders}) AND NOT EXISTS (
                    SELECT 1 FROM tower_processed_messages WHERE message_id=m.id)
                ORDER BY id LIMIT 1""",
                input_types,
            ).fetchone()
            if row is None:
                break
            message = db.receive_messages(Team.TOWER, message_id=row["id"])[0]
            try:
                if message.message_type in R3_INPUT_TYPES:
                    tower.apply_event(parse_r3_event(message), message_id=message.id)
                else:
                    tower.apply_event(parse_r2_event(message))
            except (ValueError, KeyError) as exc:
                if message.message_type in R3_INPUT_TYPES:
                    send_r3_message(
                        db,
                        Team.RADAR,
                        "tower_r3_rejected",
                        "Rejected Tower R3 event",
                        {"source_message_id": message.id, "reason": str(exc)},
                    )
                else:
                    send_r2_message(
                        db,
                        Team.RADAR,
                        "tower_r2_rejected",
                        "Rejected Tower R2 event",
                        {"source_message_id": message.id, "reason": str(exc)},
                    )
            db.connection.execute(
                "INSERT INTO tower_processed_messages VALUES (?,?)",
                (message.id, current_timestamp()),
            )
            db.connection.execute(
                "UPDATE messages SET read_at=CURRENT_TIMESTAMP WHERE id=?",
                (message.id,),
            )


def run_cycle(db, tower, *, limit=100):
    """Process R1 runway requests, R2 events, R3 events and timed releases."""
    _process_messages(db, tower, limit, R3_INPUT_TYPES)
    process_requests_with_occupancy(
        db, limit=limit, service_factory=lambda _: tower
    )
    _process_messages(db, tower, limit, R2_INPUT_TYPES)
    completed = tower.release_due()
    tower.evaluate_separation()
    return completed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--max-track-age-seconds", type=float)
    parser.add_argument("--assign", nargs=2, metavar=("AIRCRAFT", "RUNWAY"))
    args = parser.parse_args()

    with closing(create_database(args.database)) as db:
        tower = TowerR3Service(
            db, max_track_age_seconds=args.max_track_age_seconds
        )
        if args.assign:
            print(
                assign_runway_to_aircraft(
                    db, *args.assign, service_factory=lambda _: tower
                )
            )
            return
        try:
            while True:
                run_cycle(db, tower)
                if args.once:
                    return
                sleep(0.5)
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()

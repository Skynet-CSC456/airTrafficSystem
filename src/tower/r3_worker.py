"""Tower worker for the final R3 classroom simulation."""

import argparse
from contextlib import closing
from functools import partial
from time import sleep

from src.db import Team, create_database
from src.tower._r3_protocol import R3_INPUT_TYPES, parse_r3_event, send_r3_message
from src.tower._inbox import drain_inbox
from src.tower._request_protocol import R2_INPUT_TYPES
from src.tower.messaging import assign_runway_to_aircraft
from src.tower.occupancy import process_requests_with_occupancy
from src.tower.r2_worker import handle_r2_message
from src.tower.r3 import TowerR3Service


def _handle_message(db, tower, message):
    """Route R3 emergencies here; everything else follows the R2 rules."""
    if message.message_type not in R3_INPUT_TYPES:
        return handle_r2_message(db, tower, message)
    try:
        tower.apply_event(parse_r3_event(message), message_id=message.id)
    except (ValueError, KeyError) as exc:
        send_r3_message(db, Team.RADAR, "tower_r3_rejected", "Rejected Tower R3 event",
                        {"source_message_id": message.id, "reason": str(exc)})


def run_cycle(db, tower, *, limit=100):
    """Process R1 runway requests, R2 events, R3 events and timed releases."""
    handle = partial(_handle_message, db, tower)
    drain_inbox(db, R3_INPUT_TYPES, handle, limit=limit)
    process_requests_with_occupancy(
        db, limit=limit, service_factory=lambda _: tower
    )
    drain_inbox(db, R2_INPUT_TYPES, handle, limit=limit)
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

"""Opt-in backend worker for Tower R2 on a classroom simulation database."""

import argparse
from contextlib import closing
from functools import partial
from time import sleep

from src.db import Team, create_database
from src.tower._request_protocol import R2_INPUT_TYPES, parse_r2_event, send_r2_message
from src.tower._inbox import drain_inbox
from src.tower.messaging import assign_runway_to_aircraft
from src.tower.occupancy import process_requests_with_occupancy
from src.tower.r2 import TowerR2Service


def handle_r2_message(db, tower, message):
    """Apply one R2 event, answering Radar with a rejection if it is invalid."""
    try:
        tower.apply_event(parse_r2_event(message))
    except (ValueError, KeyError) as exc:
        send_r2_message(db, Team.RADAR, 'tower_r2_rejected', 'Rejected Tower R2 event',
                        {'source_message_id': message.id, 'reason': str(exc)})


def run_cycle(db, tower, *, limit=100):
    """Use the same R2 service for ordinary requests, messages and timed releases."""
    process_requests_with_occupancy(db, limit=limit, service_factory=lambda _: tower)
    drain_inbox(db, R2_INPUT_TYPES, partial(handle_r2_message, db, tower), limit=limit)
    completed = tower.release_due()
    tower.evaluate_separation()
    return completed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--max-track-age-seconds', type=float)
    parser.add_argument('--assign', nargs=2, metavar=('AIRCRAFT', 'RUNWAY'))
    args = parser.parse_args()
    with closing(create_database(args.database)) as db:
        tower = TowerR2Service(db, max_track_age_seconds=args.max_track_age_seconds)
        if args.assign:
            print(assign_runway_to_aircraft(db, *args.assign, service_factory=lambda _: tower))
            return
        try:
            while True:
                run_cycle(db, tower)
                if args.once:
                    return
                sleep(0.5)
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()

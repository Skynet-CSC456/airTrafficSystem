"""Drive the production workers against one SQLite database in a controlled order."""

from contextlib import closing
from datetime import datetime, timedelta, timezone

from src.db import Team, create_database
from src.integration.application import Application
from src.integration.consumers import consume
from src.integration.runtime import Runtime
from src.radar.conflicts import process_conflict_resolutions, send_conflict_signals
from src.shared.geometry import LATITUDE, LONGITUDE
from src.tower.r2 import TowerR2Service
from src.tower.r2_worker import run_cycle


def test_severity_two_waits_for_matching_radar_confirmation(tmp_path):
    path = tmp_path / 'conflicts.sqlite'
    app = Application(path, tower_factory=TowerR2Service)
    runtime = Runtime(app, separation_r2=True)
    for index in range(10):
        app.create_aircraft(dict(id=f'P{index}', latitude=LATITUDE, longitude=LONGITUDE,
                                 altitude=0, status='Parked'))
    for index, name in enumerate('ABCDEF'):
        app.create_aircraft(dict(id=name, latitude=10 + index, longitude=20,
                                 altitude=500, status='Landing'))
    def command_events():
        consume(db, Team.COMMAND)
        return app.snapshot()['alert_events']

    def queue():
        return [entry['aircraft_id'] for entry in app.snapshot()['queue']]

    with closing(create_database(path)) as db:
        runtime._tower_cycle(db)
        runtime._radar_cycle(db)  # Project the actual Tower queue into Radar.
        assert queue() == list('ABCDEF')
        for name, offset in [('X', 0), ('Y', 0.0001)]:
            app.create_aircraft(dict(id=name, latitude=30 + offset, longitude=40,
                                     altitude=500, status='Airborne'))
        app.update_aircraft('B', {'delay_hours': 2})
        app.update_aircraft('D', {'delay_hours': 4})
        app.update_aircraft('F', {'fuel_percent': 10})
        now = datetime.now(timezone.utc)
        assert len(send_conflict_signals(db, now=now)) == 3
        assert len(send_conflict_signals(db, now=now + timedelta(seconds=1))) == 3
        runtime._tower_cycle(db)
        assert queue() == list('BDFACE')

        events = command_events()
        conflicts = [event['metadata'] for event in events if event['message_type'] == 'conflict']
        assert {event['aircraft_id']: event['reason'] for event in conflicts} == {
            'B': 'delay_2h', 'D': 'delay_4h', 'F': 'low_fuel',
        }
        assert len(conflicts) == 3
        assert {event['message_type'] for event in events} == {'conflict', 'unsafe_separation'}
        assert sum(event['message_type'] == 'unsafe_separation' for event in events) == 1

        first = next(event for event in conflicts if event['aircraft_id'] == 'B')
        first_id = first['event_id']
        assert first_id in app.acknowledge_alert(first_id)['acknowledged_alerts']
        assert command_events() == events
        db.send_message(Team.RADAR, Team.TOWER, 'Mismatched confirmation', message_type='conflict_resolved',
                        metadata={**{key: first[key] for key in ('event_id', 'request_id', 'reason')},
                                  'schema_version': 1, 'timestamp': now.isoformat(), 'aircraft_id': 'D'})
        db.send_message(Team.RADAR, Team.TOWER, 'Stale confirmation', message_type='conflict_resolved',
                        metadata={**{key: first[key] for key in ('event_id', 'request_id', 'aircraft_id', 'reason')},
                                  'schema_version': 1, 'timestamp': (now - timedelta(seconds=1)).isoformat()})
        runtime._tower_cycle(db)
        assert command_events() == events

        process_conflict_resolutions(db)
        assert command_events() == events  # Radar replied, but Tower has not consumed the replies.
        run_cycle(db, TowerR2Service(db), limit=1)
        first_resolution, = [event for event in command_events() if event['message_type'] == 'conflict_resolved']
        assert first_resolution['metadata']['event_id'] == first_id
        assert len(command_events()) == 5  # Two Severity 2 alerts and the Severity 1 alert remain open.

        runtime._tower_cycle(db)
        final_events = command_events()
        assert {event['metadata']['event_id'] for event in final_events
                if event['message_type'] == 'conflict_resolved'} == {event['event_id'] for event in conflicts}
        assert len(final_events) == 7
        assert send_conflict_signals(db, now=now + timedelta(seconds=3)) == []
        process_conflict_resolutions(db)
        db.send_message(Team.RADAR, Team.TOWER, 'Repeated confirmation', message_type='conflict_resolved',
                        metadata={**{key: first[key] for key in ('event_id', 'request_id', 'aircraft_id', 'reason')},
                                  'schema_version': 1, 'timestamp': datetime.now(timezone.utc).isoformat()})
        runtime._tower_cycle(db)
        assert command_events() == final_events
        assert queue() == list('BDFACE')

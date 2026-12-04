"""Exercise the three R2 workers and SQLite with overlapping separation alerts."""

import time
from contextlib import closing
from itertools import combinations

import pytest

from src.db import create_database
from src.integration.application import Application
from src.integration.runtime import Runtime
from src.radar.aircraft import AircraftStore
from src.tower._r2_policy import unsafe_separation
from src.tower.r2 import TowerR2Service


def test_cluster_resolves_in_real_workers_and_command_receives_each_alert(tmp_path):
    path = tmp_path / 'cluster.sqlite'
    app = Application(path, tower_factory=TowerR2Service)
    tracks = {'SK210': (89.9619, -72.9251), 'SK211': (89.9623, -72.9255),
              'SK212': (89.9621, -72.9253)}
    for aircraft_id, (latitude, longitude) in tracks.items():
        app.create_aircraft(dict(id=aircraft_id, latitude=latitude, longitude=longitude,
                                 altitude=500, status='Airborne'))
    runtime = Runtime(app, interval=.01, separation_r2=True).start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = app.snapshot()
            alerts = [e for e in state['events'] if e['message_type']=='unsafe_separation']
            if len(alerts) == 3:
                break
            time.sleep(.02)
        else:
            pytest.fail(str(state['events']))
        assert not [e for e in state['events'] if e['message_type']=='change_position']
        for conflict_id in {e['metadata']['conflict_id'] for e in alerts}:
            app.acknowledge_alert(conflict_id)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = app.snapshot()
            resolved = [e for e in state['events'] if e['sender']=='tower' and e['recipient']=='command'
                        and e['message_type']=='unsafe_separation_resolved' and e['status']=='received']
            if len(resolved) == 3:
                break
            time.sleep(.02)
        else:
            pytest.fail(str(state['events']))
        alerts = [e for e in state['events'] if e['message_type']=='unsafe_separation']
        assert len(alerts) == 3
        assert {e['metadata']['conflict_id'] for e in resolved} == {e['metadata']['conflict_id'] for e in alerts}
        assert not state['requests'] and not state['queue']
        orders = [e['metadata'] for e in state['events'] if e['message_type']=='change_position']
        assert len(orders) == 2 and {o['aircraft_id'] for o in orders} == {'SK211', 'SK212'}
        acknowledgments = [e for e in state['events'] if e['sender']=='radar'
                           and e['message_type']=='unsafe_separation_resolved' and e['status']=='processed']
        assert {e['metadata']['conflict_id'] for e in acknowledgments} == {o['conflict_id'] for o in orders}
        with closing(create_database(path)) as db:
            persisted = AircraftStore(db).list()
            assert not any(unsafe_separation(a,b) for a,b in combinations(persisted,2))
            by_id = {a.id: a for a in persisted}
            for order in orders:
                moved = by_id[order['aircraft_id']]
                assert (moved.latitude,moved.longitude) == (order['latitude'],order['longitude'])
            assert all(a.altitude == 500 and a.status == 'Airborne' for a in persisted)
    finally:
        runtime.close()

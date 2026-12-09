"""Exercise the runtime and HTTP mode setting without substituting a fake clock."""

import json
from datetime import datetime
from threading import Thread
from time import monotonic, sleep, time
from urllib.request import Request, urlopen

import pytest

from src.integration.application import Application
from src.integration.runtime import Runtime
from src.integration.server import make_server
from src.shared.geometry import LATITUDE, LONGITUDE
from src.tower.r2 import TowerR2Service


def test_demo_delays_both_conflict_types_without_blocking_normal_instructions(tmp_path):
    app = Application(tmp_path / 'mode.sqlite', reset_root=tmp_path, tower_factory=TowerR2Service)
    runtime = Runtime(app, interval=.02, separation_r2=True).start()
    server = make_server(app, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(path, data=None, *, generation=None):
        headers = {'Content-Type': 'application/json'}
        if generation:
            headers['X-Demo-Generation'] = generation
        with urlopen(Request(f'http://127.0.0.1:{server.server_port}/api/{path}',
                             data=None if data is None else json.dumps(data).encode(),
                             headers=headers), timeout=3) as response:
            return json.load(response)

    def eventually(predicate, *, timeout=4):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            state = request('state')
            if predicate(state):
                return state
            sleep(.025)
        pytest.fail(f'Condition not met: {state}')

    def add(name, latitude, longitude=40, **fields):
        request('aircraft', dict(id=name, latitude=latitude, longitude=longitude,
                                 status='Airborne', altitude=500) | fields)

    def events(state, kind):
        return [event for event in state['alert_events'] if event['message_type'] == kind]

    try:
        assert request('state')['conflict_mode'] == 'normal'
        for index in range(10):
            add(f'P{index}', LATITUDE, LONGITUDE, status='Parked', altitude=0)
        assert request('conflict-mode', {'mode': 'demo'}) == {'mode': 'demo'}
        assert request('state')['conflict_mode'] == 'demo'
        add('FUEL', 10, status='Landing', fuel_percent=10)
        add('X', 30)
        add('Y', 30.01)
        pending = eventually(lambda s: events(s, 'conflict') and events(s, 'unsafe_separation'))
        delayed = {event['message_type']: event for event in pending['events']
                   if event['recipient'] == 'radar' and 'radar_ready_at' in (event['metadata'] or {})}
        assert set(delayed) == {'change_position', 'conflict_priority_applied'}
        due = min(event['metadata']['radar_ready_at'] for event in delayed.values())
        assert 3.5 < due - time() <= 5
        assert not events(pending, 'unsafe_separation_resolved') and not events(pending, 'conflict_resolved')
        separation = events(pending, 'unsafe_separation')[0]['metadata']
        assert request(f"alerts/{separation['conflict_id']}/acknowledge", {})['acknowledged_alerts'] == [
            separation['conflict_id']
        ]
        assert request('conflict-mode', {'mode': 'normal'}) == {'mode': 'normal'}
        add('J', 20, status='Landing', delay_hours=2)
        add('A', 50)
        add('B', 50.01)
        normal = eventually(lambda s: events(s, 'unsafe_separation_resolved') and events(s, 'conflict_resolved'))
        assert [event['metadata']['aircraft_ids'] for event in events(normal, 'unsafe_separation_resolved')] == [['A', 'B']]
        assert [event['metadata']['aircraft_id'] for event in events(normal, 'conflict_resolved')] == ['J']
        assert time() < due

        complete = eventually(lambda s: len(events(s, 'unsafe_separation_resolved')) == 2
                               and len(events(s, 'conflict_resolved')) == 2, timeout=8)
        assert all(worker['healthy'] for worker in complete['workers'].values())
        assert [event['metadata']['aircraft_ids'] for event in events(complete, 'unsafe_separation_resolved')] == [
            ['A', 'B'], ['X', 'Y']
        ]
        assert [event['metadata']['aircraft_id'] for event in events(complete, 'conflict_resolved')] == ['J', 'FUEL']
        for instruction_type, response_type, id_field in (
                ('change_position', 'unsafe_separation_resolved', 'conflict_id'),
                ('conflict_priority_applied', 'conflict_resolved', 'event_id')):
            instruction = delayed[instruction_type]['metadata']
            confirmation, = [event['metadata'] for event in complete['events']
                             if event['sender'] == 'radar' and event['message_type'] == response_type
                             and event['metadata'].get(id_field) == instruction[id_field]]
            assert datetime.fromisoformat(confirmation['timestamp']).timestamp() >= instruction['radar_ready_at']
        assert sum(event['message_type'] == 'change_position' for event in complete['events']) == 2

        request('conflict-mode', {'mode': 'demo'})
        add('C', 60)
        add('D', 60.01)
        resettable = eventually(lambda s: len(events(s, 'unsafe_separation')) == 3)
        reset = request('reset', {}, generation=resettable['generation'])
        assert reset['conflict_mode'] == 'normal'
        assert not reset['aircraft'] and not reset['alert_events'] and not reset['acknowledged_alerts']
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        runtime.close()

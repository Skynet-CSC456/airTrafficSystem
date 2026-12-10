"""End-to-end R3 HTTP behavior with real Radar, Tower, and Command workers."""

import json
from pathlib import Path
from contextlib import closing
from datetime import datetime
from threading import Thread
from time import monotonic, sleep, time
from urllib.request import Request, urlopen

import pytest

from src.db import Team, create_database
from src.integration.application import Application
from src.integration.lifecycle import Lifecycle
from src.integration.runtime import Runtime
from src.integration.server import make_server
from src.shared.geometry import LATITUDE, LONGITUDE
from src.tower.r3 import TowerR3Service


def test_r3_emergency_lifecycle_priority_and_reassignment(tmp_path, monkeypatch):
    # Skip the visualization in this HTTP test while preserving the Tower hold.
    monkeypatch.setattr(Lifecycle, 'duration', 0)
    clock_offset = 0

    def tower_factory(db):
        return TowerR3Service(db, clock=lambda: time() + clock_offset)

    path = tmp_path / 'r3.sqlite'
    app = Application(path, tower_factory=tower_factory)
    server = make_server(app, port=0, frontend=Path(__file__).resolve().parents[2] / "frontend/command/public")
    runtime = Runtime(app, interval=.02, separation_r2=True).start()
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(route, body=None, method=None):
        payload = None if body is None else json.dumps(body).encode()
        with urlopen(Request(f'http://127.0.0.1:{server.server_port}/api/{route}',
                             data=payload, method=method,
                             headers={'Content-Type': 'application/json'}), timeout=4) as response:
            return json.load(response)

    def eventually(predicate, timeout=7):
        until = monotonic() + timeout
        while monotonic() < until:
            state = request('state')
            if predicate(state):
                return state
            sleep(.025)
        pytest.fail(f'Condition not reached. Worker health: {runtime.health()}')

    def aircraft(name, latitude, longitude=40, **fields):
        return request('aircraft', dict(id=name, latitude=latitude, longitude=longitude,
                                       status='Airborne', altitude=500) | fields)

    def alert(state, kind, event_id):
        return next((event for event in state['alert_events']
                     if event['message_type'] == kind and event['metadata'].get('event_id') == event_id), None)

    def decision(state, aircraft_id, operation):
        return next((item for item in state['requests'] if item['aircraft_id'] == aircraft_id
                     and item['operation'] == operation), {})

    def queue(state):
        return [item['aircraft_id'] for item in state['queue']]

    try:
        for i in range(10):
            aircraft(f'P{i}', LATITUDE, LONGITUDE, status='Parked', altitude=0)
        for name, latitude in [('A', 10), ('B', 20), ('C', 30), ('ORD', 40)]:
            aircraft(name, latitude, status='Landing')
        eventually(lambda s: queue(s) == ['A', 'B', 'C', 'ORD'])
        with urlopen(Request(f'http://127.0.0.1:{server.server_port}/radar_sound/radar_sound.mp3',
                             headers={'Range': 'bytes=0-1'}), timeout=3) as response:
            assert response.status == 206
            assert response.headers['Content-Type'] == 'audio/mpeg'
            assert response.headers['Content-Range'].startswith('bytes 0-1/')
            assert len(response.read()) == 2

        request('conflict-mode', {'mode': 'demo'})
        aircraft('ORDINARY', 60)
        assert not decision(request('state'), 'ORDINARY', 'landing')
        aircraft('URGENT', 50, emergency_reason='hijacking')
        pending = eventually(lambda s: queue(s) == ['URGENT', 'A', 'B', 'C', 'ORD']
                             and any(e['message_type'] == 'emergency' for e in s['alert_events']))
        emergency, = [e for e in pending['alert_events'] if e['message_type'] == 'emergency']
        first_id = emergency['metadata']['event_id']
        assert alert(pending, 'emergency', first_id)['metadata']['severity'] == 0
        assert not alert(pending, 'emergency_resolved', first_id)
        urgent = next(a for a in pending['aircraft'] if a['id'] == 'URGENT')
        assert urgent['flight'] is None
        assert decision(pending, 'URGENT', 'landing')['outcome'] == 'queued'
        assert next(a for a in pending['aircraft'] if a['id'] == 'URGENT')['status'] == 'Airborne'
        action, = [e['metadata'] for e in pending['events'] if e['message_type'] == 'emergency_priority_applied']
        assert action['request_id'] is None
        assert action['radar_ready_at'] == pytest.approx(
            datetime.fromisoformat(action['timestamp']).timestamp() + 5)
        acknowledgment = request(f'alerts/{first_id}/acknowledge', {})
        assert first_id in acknowledgment['acknowledged_alerts']
        assert not alert(acknowledgment, 'emergency_resolved', first_id)

        # Switching to Normal does not shorten the outstanding Demo instruction.
        request('conflict-mode', {'mode': 'normal'})
        older = request('emergencies', {'aircraft_id': 'C', 'reason': 'sick_passenger'})
        normal = eventually(lambda s: alert(s, 'emergency_resolved', older['event_id']))
        assert time() < action['radar_ready_at']
        assert queue(normal) == ['C', 'URGENT', 'A', 'B', 'ORD']
        assert not alert(normal, 'emergency_resolved', first_id)

        complete = eventually(lambda s: alert(s, 'emergency_resolved', first_id))
        confirmation, = [e for e in complete['events'] if e['sender'] == 'radar'
                         and e['message_type'] == 'emergency_resolved'
                         and e['metadata']['event_id'] == first_id]
        assert confirmation['status'] == 'processed'
        assert datetime.fromisoformat(confirmation['metadata']['timestamp']).timestamp() >= action['radar_ready_at']
        assert queue(complete) == ['C', 'URGENT', 'A', 'B', 'ORD']
        queued_before = decision(complete, 'B', 'landing')['request_id']
        request('aircraft/B', {'emergency_reason': 'hijacking', 'altitude': 750}, method='PATCH')
        edited = eventually(lambda s: queue(s) == ['B', 'C', 'URGENT', 'A', 'ORD']
                            and any(e['message_type'] == 'emergency_resolved'
                                    and e['metadata']['aircraft_id'] == 'B' for e in s['alert_events']))
        assert decision(edited, 'B', 'landing')['request_id'] == queued_before
        request('aircraft/B', {'altitude': 800}, method='PATCH')
        with app.lock, closing(create_database(path)) as db:
            db.send_message(Team.RADAR, Team.TOWER, 'repeat', message_type='emergency',
                            metadata={k:v for k,v in older.items() if k != 'request_id'})
        request('aircraft/ORD', {'fuel_percent': 10}, method='PATCH')
        mixed = eventually(lambda s: queue(s) == ['B', 'C', 'URGENT', 'ORD', 'A']
                           and any(e['message_type'] == 'conflict_resolved' for e in s['alert_events']))
        assert sum(e['message_type'] == 'emergency' for e in mixed['alert_events']) == 3
        assert all(worker['healthy'] for worker in mixed['workers'].values())

        request('requests', {'aircraft_id': 'P0', 'operation': 'departure', 'request_id': 'depart-P0'})
        eventually(lambda s: any(a['id'] == 'P0' and a['radar_clearance']
                                 and a['radar_clearance']['operation'] == 'departure' for a in s['aircraft']))
        request('operations/depart-P0/begin', {})
        request('operations/depart-P0/complete', {})
        holding = request('state')
        assert next(r for r in holding['airport']['runways'] if r['id'] == 'R1')['release_eligible_at'] > time()
        assert not next(r for r in holding['airport']['runways'] if r['id'] == 'R1')['available']
        assert queue(holding)[0] == 'B'
        with app.lock:
            clock_offset = 30
        reassigned = eventually(lambda s: decision(s, 'B', 'landing').get('outcome') == 'cleared')
        assert decision(reassigned, 'B', 'landing')['runway_id'] == 'R1'
        assert queue(reassigned) == ['C', 'URGENT', 'ORD', 'A']
        assert sum(e['message_type'] == 'runway_request' and e['metadata'].get('aircraft_id') == 'URGENT'
                   for e in reassigned['events']) == 1
        aircraft('LANDING-E', 70, status='Landing', emergency_reason='sick_passenger')
        landing = eventually(lambda s: queue(s)[0] == 'LANDING-E')
        assert sum(e['message_type'] == 'runway_request' and e['metadata'].get('aircraft_id') == 'LANDING-E'
                   for e in landing['events']) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        runtime.close()

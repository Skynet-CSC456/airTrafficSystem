"""Exercise the persisted departure, hold, queue, and Radar landing state."""

from contextlib import closing
from time import time

from src.db import Team, create_database
from src.integration.application import Application
from src.integration.consumers import consume
from src.integration.lifecycle import Lifecycle
from src.integration.runtime import Runtime
from src.radar.aircraft import AircraftStore
from src.shared.geometry import LATITUDE, LONGITUDE
from src.tower.r2 import TowerR2Service


def test_departure_release_promotes_arrival_without_separation_from_departed_track(tmp_path, monkeypatch):
    monkeypatch.setattr(Lifecycle, 'duration', 0)
    now = time()
    clock = [now]

    def tower(db):
        return TowerR2Service(db, clock=lambda: clock[0])

    app = Application(tmp_path / 'departure.sqlite', tower_factory=tower)
    runtime = Runtime(app, separation_r2=True)
    for name in ['S1', *[f'P{i}' for i in range(2, 11)]]:
        app.create_aircraft(dict(id=name, latitude=LATITUDE, longitude=LONGITUDE, altitude=0, status='Parked'))

    def runway():
        return app.snapshot()['airport']['runways'][0]

    with closing(create_database(app.database)) as db:
        app.request_clearance(dict(aircraft_id='S1', operation='departure', request_id='depart-S1'))
        runtime._tower_cycle(db)
        consume(db, Team.RADAR)
        assert runway()['aircraft_id'] == 'S1'
        assert runway()['release_eligible_at'] is None
        departure = app.begin('depart-S1')
        assert departure['points'][0] == runway()['points'][-1]
        app.complete('depart-S1')
        assert runway()['release_eligible_at'] == now + 30

        point = departure['points'][-1]
        app.create_aircraft(dict(id='WAIT', **point, altitude=500, status='Landing'))
        clock[0] = now + 29.99
        runtime._tower_cycle(db)
        assert [item['aircraft_id'] for item in app.snapshot()['queue']] == ['WAIT']
        assert runway()['aircraft_id'] == 'S1' and not runway()['available']
        assert not db.receive_messages(Team.COMMAND, sender=Team.TOWER, message_type='unsafe_separation')

        clock[0] = now + 30
        runtime._tower_cycle(db)
        consume(db, Team.RADAR)
        state = app.snapshot()
        assert not state['queue']
        assert runway()['aircraft_id'] == 'WAIT' and not runway()['available']
        assert runway()['release_eligible_at'] is None
        departed = next(item for item in state['aircraft'] if item['id'] == 'S1')
        assert departed['radar_clearance']['outcome'] == 'completed'
        assert departed['departure_completed_at'] is not None
        app.create_aircraft(dict(id='NEW', **point, altitude=500, status='Landing'))
        runtime._tower_cycle(db)
        alert, = db.receive_messages(Team.COMMAND, sender=Team.TOWER, message_type='unsafe_separation')
        assert alert.metadata['aircraft_ids'] == ['NEW', 'WAIT']

        landing = app.begin('request-WAIT')
        app.complete('request-WAIT')
        persisted = AircraftStore(db).get('WAIT')
        assert (persisted.latitude, persisted.longitude, persisted.status) == (
            landing['points'][-1]['latitude'], landing['points'][-1]['longitude'], 'Parked')
        runtime._radar_cycle(db)  # The old observation cannot overwrite the landing.
        refreshed = next(item for item in app.snapshot()['aircraft'] if item['id'] == 'WAIT')
        assert all(refreshed[axis] == runway()['points'][-1][axis] for axis in ('latitude', 'longitude'))
        assert AircraftStore(db).get('S1').status == 'Departing'


def test_overlapping_landings_end_only_pairs_with_confirmed_grounded_tracks(tmp_path, monkeypatch):
    monkeypatch.setattr(Lifecycle, 'duration', 0)
    now = time()
    app = Application(tmp_path / 'landings.sqlite', tower_factory=lambda db: TowerR2Service(db, clock=lambda: now))
    runtime = Runtime(app, separation_r2=True)
    for aircraft_id in ('A', 'B', 'C'):
        app.create_aircraft(dict(id=aircraft_id, latitude=LATITUDE + .015, longitude=LONGITUDE,
                                 altitude=500, status='Landing'))

    with closing(create_database(app.database)) as db:
        runtime._tower_cycle(db)
        consume(db, Team.RADAR)  # Apply clearances before any separation correction.
        consume(db, Team.COMMAND)
        state = app.snapshot()
        alerts = {tuple(event['metadata']['aircraft_ids']): event['metadata']['conflict_id']
                  for event in state['alert_events']}
        assert set(alerts) == {('A', 'B'), ('A', 'C'), ('B', 'C')}
        assert len(set(alerts.values())) == 3
        assert sum(event['message_type'] == 'change_position' for event in state['events']) > 0
        plans = {name: app.begin(f'request-{name}') for name in ('A', 'B', 'C')}
        assert len({plan['runway_id'] for plan in plans.values()}) == 3

        for name, expected_pairs in (
                ('A', {('A', 'B'), ('A', 'C')}),
                ('B', set(alerts)),
                ('C', set(alerts))):
            # The integrated Radar completion writes Parked and commits Tower's
            # completion report; the 30-second runway hold has not elapsed.
            assert app.complete(f'request-{name}')['outcome'] == 'cleared'
            assert AircraftStore(db).get(name).status == 'Parked'
            runtime._tower_cycle(db)
            consume(db, Team.COMMAND)
            events = app.snapshot()['alert_events']
            ended = [event['metadata'] for event in events if event['message_type'] == 'unsafe_separation_ended']
            assert {tuple(item['aircraft_ids']) for item in ended} == expected_pairs
            assert len(ended) == len(expected_pairs)
            assert all(item['ended_reason'] == 'aircraft_landed' for item in ended)
            assert all(item['conflict_id'] == alerts[tuple(item['aircraft_ids'])] for item in ended)
            assert not any(event['message_type'] == 'unsafe_separation_resolved' for event in events)

        runtime._radar_cycle(db)  # Late corrections are stale against the persisted parked tracks.
        runtime._tower_cycle(db)
        consume(db, Team.COMMAND)
        assert app.snapshot()['alert_events'] == events
        assert not db.receive_messages(Team.TOWER, sender=Team.RADAR, message_type='unsafe_separation_resolved')

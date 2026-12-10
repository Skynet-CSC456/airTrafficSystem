"""REQ-TWR-010, REQ-TWR-011 and REQ-TWR-012 without a UI or another team worker."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from src.db import Team, create_database
from src.radar.aircraft import AircraftState, AircraftStore
from src.radar.separation import process_unsafe_separation
from src.tower._r2_policy import advance_in_queue, unsafe_separation
from src.tower.r2 import TowerR2Service
from src.tower.r2_worker import run_cycle

START = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)


@pytest.fixture
def system(tmp_path):
    clock = SimpleNamespace(now=START.timestamp())
    path = str(tmp_path / 'r2.db')
    with closing(create_database(path)) as db:
        tower = TowerR2Service(db, clock=lambda: clock.now, max_track_age_seconds=60)
        tower.airports.create_airport('JFK', 22000, 40, -73, ['R1'])
        yield db, tower, AircraftStore(db), clock, path


def plane(store, name, *, parked=False, latitude=40, longitude=-73):
    return store.create(AircraftState(name, latitude, longitude, 'Parked' if parked else 'Landing',
                                      0 if parked else 500, START.strftime('%Y-%m-%dT%H:%M:%S')))


def update(store, name, **changes):
    assert store.update(replace(store.get(name), timestamp='2026-11-16T12:00:01', **changes))


def send(db, message_type, event_id, **fields):
    return db.send_message(Team.RADAR, Team.TOWER, message_type, message_type=message_type,
                           metadata=dict(schema_version=1, event_id=event_id,
                                         timestamp=START.isoformat(), **fields))


def conflict(db, name, reason, event_id, *, emergency=False):
    return send(db, 'conflict', event_id, request_id=name, aircraft_id=name, reason=reason,
                emergency=emergency)


def queue(tower):
    decisions = tower.list_queue('JFK')
    assert [item['queue_position'] for item in decisions] == list(range(1, len(decisions) + 1))
    return [item['aircraft_id'] for item in decisions]


def messages(db, recipient, *types):
    return [message for message in db.receive_messages(recipient, sender=Team.TOWER)
            if message.message_type in types]


def test_pure_queue_move_is_stable_and_clamps_at_front():
    assert advance_in_queue('ABCDE', 'D', 2) == list('ADBCE')
    assert advance_in_queue('ABC', 'B', 3) == list('BAC')


def test_priorities_apply_to_actual_fifo_and_do_not_stack(system):
    db, tower, store, clock, path = system
    plane(store, 'P', parked=True)
    tower.park_aircraft('P', 'JFK')
    for name in 'ABCDE':
        plane(store, name, latitude=40, longitude=-73 + 15 * ('ABCDE'.index(name)))
        tower.request_runway(name, name, 'JFK', 'landing')
    assert queue(tower) == list('ABCDE')
    conflict(db, 'D', 'delay_2h', 'D2')
    run_cycle(db, tower)
    assert queue(tower) == list('ABDCE')
    conflict(db, 'D', 'delay_4h', 'D4')
    run_cycle(db, tower)
    assert queue(tower) == list('ADBCE')
    conflict(db, 'E', 'low_fuel', 'EF')
    run_cycle(db, tower)
    assert queue(tower) == list('AEDBC')
    conflict(db, 'E', 'delay_4h', 'E-lower')
    conflict(db, 'D', 'delay_4h', 'D4')
    conflict(db, 'D', 'delay_4h', 'D4-repeat')
    with closing(create_database(path)) as restarted:
        service = TowerR2Service(restarted, clock=lambda: clock.now)
        run_cycle(restarted, service)
        run_cycle(restarted, service)
        assert queue(service) == list('AEDBC')
    data = messages(db, Team.COMMAND, 'conflict', 'conflict_resolved')
    assert [message.metadata['event_id'] for message in data] == ['D2', 'D4', 'EF', 'E-lower', 'D4-repeat']
    assert all(message.metadata['severity'] == 2 for message in data)
    assert [message.metadata['event_id'] for message in messages(db, Team.RADAR, 'conflict_priority_applied')].count('D4') == 1


def test_assignment_deadline_survives_restart_and_gates_actual_promotion(system):
    db, tower, store, clock, path = system
    plane(store, 'P', parked=True)
    tower.park_aircraft('P', 'JFK')
    for name in 'ABCD':
        plane(store, name)
        tower.request_runway(name, name, 'JFK', 'landing')
    conflict(db, 'D', 'low_fuel', 'fuel')
    run_cycle(db, tower)
    assert queue(tower) == list('DABC')
    db.send_message(Team.RADAR, Team.TOWER, 'Depart', message_type='runway_request',
                    metadata=dict(schema_version=1, request_id='depart', aircraft_id='P',
                                  airport_id='JFK', operation='departure', timestamp=START.isoformat()))
    run_cycle(db, tower)
    deadline = tower.release_eligible_at('depart')
    assert deadline == clock.now + 30
    assert tower.occupancy(aircraft_id='P')[0]['phase'] == 'departing'
    assert not tower.airports.list_runways('JFK')[0]['available']
    clock.now += 29
    update(store, 'P', status='Departing', altitude=500)
    send(db, 'operation_finished', 'finish', request_id='depart', aircraft_id='P', operation='departure')
    assert run_cycle(db, tower) == []
    assert tower.get_decision('depart')['outcome'] == 'cleared'
    assert not messages(db, Team.COMMAND, 'runway_completed')
    with pytest.raises(ValueError, match='release deadline'):
        tower.cancel_request('depart')
    with closing(create_database(path)) as restarted:
        service = TowerR2Service(restarted, clock=lambda: clock.now)
        assert service.release_eligible_at('depart') == deadline
        clock.now += 1
        completed, = run_cycle(restarted, service)
        assert completed['outcome'] == 'completed'
        assert service.occupancy(aircraft_id='P') == []
        assert service.get_decision('D')['runway_id'] == 'R1'
        assert service.release_eligible_at('D') == clock.now + 30
        assert queue(service) == list('ABC')
        send(db, 'operation_finished', 'finish', request_id='depart', aircraft_id='P', operation='departure')
        assert run_cycle(restarted, service) == []
    assert len(messages(db, Team.COMMAND, 'runway_completed')) == 1


def test_landing_keeps_stationary_ownership_after_deadline(system):
    _, tower, store, clock, _ = system
    plane(store, 'A')
    tower.request_runway('A', 'A', 'JFK', 'landing')
    plane(store, 'B')
    tower.request_runway('B', 'B', 'JFK', 'landing')
    clock.now += 30
    assert tower.release_due() == []
    assert tower.get_decision('A')['outcome'] == 'cleared'
    with pytest.raises(ValueError, match='Radar state'):
        tower.complete_request('A')
    update(store, 'A', status='Parked', altitude=0)
    assert tower.complete_request('A')['outcome'] == 'completed'
    assert tower.occupancy(aircraft_id='A')[0]['phase'] == 'parked'
    assert not tower.airports.list_runways('JFK')[0]['available']
    assert queue(tower) == ['B']


@pytest.mark.parametrize(('left', 'right', 'expected'), [
    ((0, 0), (.09, .09), True),
    ((0, 0), (.1, .01), False),
    ((0, 0), (.01, -.1), False),
    ((40, -73), (40.1, -73.01), False),
    ((40, -73), (40.01, -72.9), False),
    ((40, -73), (40.0999999999, -73.01), True),
    ((0, 179.975), (0, -179.975), True),
    ((0, 179.95), (0, -179.95), False),
    ((0, 180), (0, -180), True),
])
def test_separation_at_point_one_degree_on_either_axis(left, right, expected):
    def point(coordinates):
        return SimpleNamespace(latitude=coordinates[0], longitude=coordinates[1])
    assert unsafe_separation(point(left), point(right)) is expected


def test_separation_alert_is_correlated_and_resolves_only_with_radar_data(system):
    db, tower, store, clock, _ = system
    plane(store, 'A', latitude=40, longitude=-73)
    plane(store, 'B', latitude=40.04, longitude=-73.04)
    run_cycle(db, tower)
    alert, = messages(db, Team.COMMAND, 'unsafe_separation')
    assert alert.metadata['aircraft_ids'] == ['A', 'B']
    assert alert.metadata['severity'] == 1
    send(db, 'unsafe_separation_resolved', 'early', conflict_id=alert.metadata['conflict_id'])
    run_cycle(db, tower)
    assert len(messages(db, Team.COMMAND, 'unsafe_separation')) == 1
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    clock.now += 1
    assert process_unsafe_separation(db, now=datetime.fromtimestamp(clock.now, timezone.utc)) == ['B']
    tower.evaluate_separation()
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    run_cycle(db, tower)
    resolved, = messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    assert resolved.metadata['conflict_id'] == alert.metadata['conflict_id']
    assert not resolved.metadata['active']


def test_stale_data_neither_opens_nor_clears_alert(system):
    db, tower, store, clock, _ = system
    plane(store, 'A')
    plane(store, 'B')
    clock.now += 61
    tower.evaluate_separation()
    assert not messages(db, Team.COMMAND, 'unsafe_separation')
    clock.now -= 61
    tower.evaluate_separation()
    clock.now += 61
    store.delete('B')
    tower.evaluate_separation()
    assert len(messages(db, Team.COMMAND, 'unsafe_separation')) == 1
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')


def test_malformed_emergency_and_wrong_aircraft_leave_order_alone(system):
    db, tower, store, _, _ = system
    tower.airports.update_runway_status('JFK', 'R1', False)
    plane(store, 'A')
    tower.request_runway('A', 'A', 'JFK', 'landing')
    bad = conflict(db, 'A', 'low_fuel', 'bad', emergency=True)
    missing = send(db, 'conflict', 'missing', request_id='A', reason='low_fuel')
    wrong = send(db, 'operation_finished', 'wrong', request_id='A', aircraft_id='B', operation='landing')
    run_cycle(db, tower)
    run_cycle(db, tower)
    assert queue(tower) == ['A']
    assert [msg.metadata['source_message_id'] for msg in messages(db, Team.RADAR, 'tower_r2_rejected')] == [
        bad, missing, wrong,
    ]
    assert not messages(db, Team.COMMAND, 'conflict')


def test_concurrent_workers_dedupe_one_event_and_roll_back_failed_delivery(system, monkeypatch):
    db, tower, store, clock, path = system
    tower.airports.update_runway_status('JFK', 'R1', False)
    for name in 'ABC':
        plane(store, name)
        tower.request_runway(name, name, 'JFK', 'landing')
    conflict(db, 'C', 'delay_2h', 'retry')
    conflict(db, 'C', 'delay_2h', 'retry')
    original = db.send_message

    def fail(sender, recipient, content, **kwargs):
        if kwargs.get('message_type') == 'conflict_priority_applied':
            raise RuntimeError('Simulated write failure')
        return original(sender, recipient, content, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(db, 'send_message', fail)
        with pytest.raises(RuntimeError, match='Simulated write failure'):
            run_cycle(db, tower)
    assert queue(tower) == list('ABC')
    assert not messages(db, Team.COMMAND, 'conflict')

    def worker():
        with closing(create_database(path)) as connection:
            run_cycle(connection, TowerR2Service(connection, clock=lambda: clock.now))

    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: worker(), range(2)))
    assert queue(tower) == list('ACB')
    assert len(messages(db, Team.COMMAND, 'conflict')) == 1


def test_repeated_one_second_signals_do_not_stack_across_restart(system):
    db, tower, store, clock, path = system
    for name in 'ABCDE':
        plane(store, name)
        tower.request_runway(name, name, 'JFK', 'landing')
    for second in range(4):
        db.send_message(Team.RADAR, Team.TOWER, 'Conflict', message_type='conflict', metadata={
            'schema_version': 1, 'event_id': 'fuel-E' if second < 2 else f'retry-{second}',
            'timestamp': datetime.fromtimestamp(clock.now + second, timezone.utc).isoformat(),
            'request_id': 'E', 'aircraft_id': 'E', 'reason': 'low_fuel', 'emergency': False,
        })
        with closing(create_database(path)) as restarted:
            run_cycle(restarted, TowerR2Service(restarted, clock=lambda: clock.now))
    assert queue(tower) == list('EBCD')
    assert len(messages(db, Team.COMMAND, 'conflict')) == 3
    assert not messages(db, Team.RADAR, 'tower_r2_rejected')


def test_corrective_target_checks_other_tracks_and_wraps_at_pole(system):
    from src.tower._r2_policy import corrective_target
    db, tower, store, clock, _ = system
    plane(store, 'A', latitude=89.95, longitude=179.99)
    plane(store, 'B', latitude=89.95, longitude=-179.99)
    plane(store, 'C', latitude=89.85, longitude=-179.89)
    target = corrective_target(store.get('B'), store.list())
    assert target == pytest.approx({'latitude': 89.85, 'longitude': 179.91,
                                    'latitude_step': -.1, 'longitude_step': -.1})
    run_cycle(db, tower)
    order, = messages(db, Team.RADAR, 'change_position')
    assert order.metadata['aircraft_id'] == 'B'
    assert order.metadata['aircraft_ids'] == ['A', 'B']
    assert order.metadata['observed_position'] == {'latitude': 89.95, 'longitude': -179.99}
    assert order.metadata['observed_at'] == store.get('B').timestamp
    assert store.get('B').latitude == 89.95
    run_cycle(db, tower)
    assert len(messages(db, Team.RADAR, 'change_position')) == 1
    assert not store.update(replace(store.get('B'), latitude=target['latitude'], longitude=target['longitude']))
    run_cycle(db, tower)
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    clock.now += 1
    assert process_unsafe_separation(db, now=datetime.fromtimestamp(clock.now, timezone.utc)) == ['B']
    run_cycle(db, tower)
    resolved, = messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    assert resolved.metadata['conflict_id'] == order.metadata['conflict_id']


def test_manual_assignment_uses_r2_deadline_and_authoritative_fifo(system):
    from src.tower.messaging import assign_runway_to_aircraft
    db, tower, store, clock, _ = system
    plane(store, 'A')
    plane(store, 'B')
    assigned = assign_runway_to_aircraft(db, 'A', 'R1', service_factory=lambda _: tower)
    assert tower.release_eligible_at(assigned['request_id']) == clock.now + 30
    with pytest.raises(ValueError, match='No safe runway'):
        assign_runway_to_aircraft(db, 'B', 'R1', service_factory=lambda _: tower)
    update(store, 'A', status='Parked', altitude=0)
    clock.now += 29
    assert tower.complete_request(assigned['request_id'])['outcome'] == 'cleared'
    clock.now += 1
    completed, = tower.release_due()
    assert completed['request_id'] == assigned['request_id']
    assert tower.occupancy(aircraft_id='A')[0]['phase'] == 'parked'


def test_correction_can_reach_latitude_bound_and_wrap_eastbound(system):
    from src.tower._r2_policy import corrective_target
    _, _, store, _, _ = system
    plane(store, 'A', latitude=89.9, longitude=179.96)
    plane(store, 'B', latitude=89.88, longitude=179.95)
    target = corrective_target(store.get('A'), store.list())
    assert target == pytest.approx({'latitude': 90, 'longitude': -179.94,
                                    'latitude_step': .1, 'longitude_step': .1})


def test_stale_correction_is_replanned_and_does_not_duplicate_alert(system):
    from src.radar.separation import process_unsafe_separation
    db, tower, store, clock, _ = system
    plane(store, 'A')
    plane(store, 'B', latitude=40.03)
    run_cycle(db, tower)
    first, = messages(db, Team.RADAR, 'change_position')
    run_cycle(db, tower)
    assert messages(db, Team.RADAR, 'change_position') == [first]
    clock.now += 1
    update(store, 'B', latitude=40.04)
    assert not process_unsafe_separation(db, now=datetime.fromtimestamp(clock.now, timezone.utc))
    run_cycle(db, tower)
    _, retry = messages(db, Team.RADAR, 'change_position')
    assert retry.metadata['observed_at'] == store.get('B').timestamp
    assert retry.metadata['conflict_id'] == first.metadata['conflict_id']
    assert retry.metadata['correction_id'] != first.metadata['correction_id']
    clock.now += 1
    assert process_unsafe_separation(db, now=datetime.fromtimestamp(clock.now, timezone.utc)) == ['B']
    run_cycle(db, tower)
    assert len(messages(db, Team.COMMAND, 'unsafe_separation')) == 1
    resolved, = messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    assert resolved.metadata['conflict_id'] == first.metadata['conflict_id']


def test_rejected_correction_retries_are_bounded_for_unchanged_tracks(system, monkeypatch):
    from src.radar import separation as radar
    db, tower, store, clock, _ = system
    plane(store, 'A')
    plane(store, 'B')
    with monkeypatch.context() as patch:
        patch.setattr(radar, 'update_aircraft_position', lambda *args: False)
        for _ in range(8):
            run_cycle(db, tower)
            assert not radar.process_unsafe_separation(db, now=START)
    orders = messages(db, Team.RADAR, 'change_position')
    assert [m.metadata['aircraft_id'] for m in orders] == ['B', 'B', 'A', 'A']
    assert len({m.metadata['correction_id'] for m in orders}) == 4
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    clock.now += 1
    update(store, 'B', longitude=-73.01)
    run_cycle(db, tower)
    clock.now += 1
    assert radar.process_unsafe_separation(db, now=datetime.fromtimestamp(clock.now, timezone.utc)) == ['B']
    run_cycle(db, tower)
    assert len(messages(db, Team.COMMAND, 'unsafe_separation')) == 1
    assert len(messages(db, Team.COMMAND, 'unsafe_separation_resolved')) == 1


def test_active_separation_alert_ends_on_departure_without_radar_confirmation(system):
    db, tower, store, clock, _ = system
    plane(store, 'S1', parked=True)
    tower.park_aircraft('S1', 'JFK')
    assert tower.request_runway('depart-S1', 'S1', 'JFK', 'departure')['outcome'] == 'cleared'
    plane(store, 'WAIT')
    clock.now += 1
    update(store, 'S1', status='Departing', altitude=500)
    tower.evaluate_separation()
    alert, = messages(db, Team.COMMAND, 'unsafe_separation')

    tower.complete_request('depart-S1')
    tower.evaluate_separation()
    tower.evaluate_separation()
    ended, = messages(db, Team.COMMAND, 'unsafe_separation_ended')
    assert ended.metadata['conflict_id'] == alert.metadata['conflict_id']
    assert ended.metadata['active'] is False
    assert not messages(db, Team.COMMAND, 'unsafe_separation_resolved')
    assert tower.get_decision('depart-S1')['outcome'] == 'cleared'


def test_parked_track_alone_does_not_end_an_existing_separation_alert(system):
    db, tower, store, clock, _ = system
    plane(store, 'A')
    plane(store, 'B')
    assert tower.request_runway('land-B', 'B', 'JFK', 'landing')['outcome'] == 'cleared'
    tower.evaluate_separation()
    assert len(messages(db, Team.COMMAND, 'unsafe_separation')) == 1
    clock.now += 1
    update(store, 'B', status='Parked', altitude=0)
    tower.evaluate_separation()
    assert not messages(db, Team.COMMAND, 'unsafe_separation_ended', 'unsafe_separation_resolved')


def queued_landings(tower, store, names):
    plane(store, 'P', parked=True)
    tower.park_aircraft('P', 'JFK')
    for index, name in enumerate(names):
        plane(store, name, longitude=-73 + 15 * index)
        tower.request_runway(name, name, 'JFK', 'landing')


def test_emergency_moves_to_top_and_keeps_declaration_order(system):
    """REQ-TWR-013."""
    db, tower, store, clock, path = system
    queued_landings(tower, store, 'ABCDE')
    conflict(db, 'D', 'emergency', 'DE', emergency=True)
    run_cycle(db, tower)
    assert queue(tower) == list('DABCE')
    conflict(db, 'C', 'emergency', 'CE', emergency=True)
    run_cycle(db, tower)
    assert queue(tower) == list('DCABE')
    # Nonemergency priority never passes an emergency, and cannot move one.
    conflict(db, 'E', 'low_fuel', 'EF')
    conflict(db, 'C', 'delay_4h', 'C4')
    run_cycle(db, tower)
    assert queue(tower) == list('DCEAB')
    # A repeat does not reorder, and the order survives a restart.
    conflict(db, 'C', 'emergency', 'CE', emergency=True)
    with closing(create_database(path)) as restarted:
        service = TowerR2Service(restarted, clock=lambda: clock.now)
        run_cycle(restarted, service)
        assert queue(service) == list('DCEAB')


def test_emergency_follows_the_conflict_message_workflow(system):
    db, tower, store, clock, path = system
    queued_landings(tower, store, 'AB')
    conflict(db, 'B', 'emergency', 'BE', emergency=True)
    run_cycle(db, tower)
    (alert,) = messages(db, Team.COMMAND, 'conflict')
    assert (alert.content, alert.metadata['severity'], alert.metadata['reason']) == ('Emergency', 0, 'emergency')
    (applied,) = messages(db, Team.RADAR, 'conflict_priority_applied')
    assert not messages(db, Team.COMMAND, 'conflict_resolved')
    db.send_message(Team.RADAR, Team.TOWER, 'Conflict Resolved', message_type='conflict_resolved',
                    metadata=dict(schema_version=1, event_id='BE', request_id='B', aircraft_id='B',
                                  reason='emergency', timestamp=datetime.now(timezone.utc).isoformat()))
    run_cycle(db, tower)
    (resolved,) = messages(db, Team.COMMAND, 'conflict_resolved')
    assert resolved.metadata['severity'] == 0


def test_emergency_flag_must_match_reason(system):
    db, tower, store, clock, path = system
    queued_landings(tower, store, 'AB')
    conflict(db, 'B', 'emergency', 'unflagged')
    run_cycle(db, tower)
    assert queue(tower) == list('AB')
    assert not messages(db, Team.COMMAND, 'conflict')


def test_queued_departure_emergency_moves_to_top(system):
    db, tower, store, clock, path = system
    queued_landings(tower, store, 'AB')
    plane(store, 'Q', parked=True, longitude=-30)
    tower.request_runway('Q', 'Q', 'JFK', 'departure')
    assert queue(tower)[-1] == 'Q'
    conflict(db, 'Q', 'emergency', 'QE', emergency=True)
    run_cycle(db, tower)
    assert queue(tower)[0] == 'Q'


def test_only_an_emergency_may_omit_the_runway_request(system):
    db, tower, store, clock, path = system
    for name, reason, flag in (('A', 'emergency', True), ('B', 'low_fuel', False)):
        send(db, 'conflict', name, request_id='no-request', aircraft_id=name, reason=reason, emergency=flag)
    run_cycle(db, tower)
    assert [m.metadata['aircraft_id'] for m in messages(db, Team.COMMAND, 'conflict')] == ['A']
    assert len(messages(db, Team.RADAR, 'tower_r2_rejected')) == 1

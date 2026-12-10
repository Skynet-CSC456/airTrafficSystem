"""REQ-TWR-013 acceptance tests for Tower R3 emergencies."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src.db import Team, create_database
from src.radar.aircraft import AircraftState, AircraftStore
from src.tower.r3 import TowerR3Service
from src.tower.r3_worker import run_cycle

START = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


@pytest.fixture
def system(tmp_path):
    path = tmp_path / "tower-r3.sqlite"
    with closing(create_database(path)) as db:
        tower = TowerR3Service(db, clock=lambda: START.timestamp())
        tower.airports.create_airport("JFK", 22000, 40, -73, ["R1"])
        tower.airports.update_runway_status("JFK", "R1", False)
        store = AircraftStore(db)
        yield db, tower, store


def plane(store, aircraft_id):
    store.create(
        AircraftState(
            aircraft_id,
            40,
            -73,
            "Landing",
            500,
            START.strftime("%Y-%m-%dT%H:%M:%S"),
        )
    )


def radar_event(db, message_type, event_id, **fields):
    timestamp = fields.pop("timestamp", START.isoformat())
    return db.send_message(
        Team.RADAR,
        Team.TOWER,
        message_type,
        message_type=message_type,
        metadata={
            "schema_version": 1,
            "event_id": event_id,
            "timestamp": timestamp,
            **fields,
        },
    )


def queue(tower):
    return [item["aircraft_id"] for item in tower.list_queue("JFK")]


def messages(db, recipient, *types):
    return [
        message
        for message in db.receive_messages(recipient, sender=Team.TOWER)
        if message.message_type in types
    ]


@pytest.mark.parametrize("reason", ["hijacking", "sick_passenger"])
def test_emergency_moves_aircraft_to_top_and_waits_for_radar_resolution(
    system, reason
):
    db, tower, store = system
    for name in "ABC":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")
    assert queue(tower) == ["A", "B", "C"]

    radar_event(
        db,
        "emergency",
        "emergency-C",
        request_id="C",
        aircraft_id="C",
        reason=reason,
    )
    run_cycle(db, tower)

    assert queue(tower) == ["C", "A", "B"]
    alert, = messages(db, Team.COMMAND, "emergency")
    assert alert.metadata["event_id"] == "emergency-C"
    assert alert.metadata["severity"] == 0

    applied, = messages(db, Team.RADAR, "emergency_priority_applied")
    assert applied.metadata["request_id"] == "C"
    assert not messages(db, Team.COMMAND, "emergency_resolved")

    radar_event(
        db,
        "emergency_resolved",
        "emergency-C",
        request_id="C",
        aircraft_id="C",
        reason=reason,
        timestamp=(START + timedelta(seconds=1)).isoformat(),
    )
    run_cycle(db, tower)

    resolved, = messages(db, Team.COMMAND, "emergency_resolved")
    assert resolved.metadata["event_id"] == "emergency-C"
    assert resolved.metadata["severity"] == 0


def test_repeated_emergency_event_is_idempotent(system):
    db, tower, store = system
    for name in "ABC":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")

    for second in range(3):
        radar_event(
            db,
            "emergency",
            "same-event",
            request_id="C",
            aircraft_id="C",
            reason="hijacking",
            timestamp=(START + timedelta(seconds=second)).isoformat(),
        )
        run_cycle(db, tower)

    assert queue(tower) == ["C", "A", "B"]
    assert len(messages(db, Team.COMMAND, "emergency")) == 1
    assert len(messages(db, Team.RADAR, "emergency_priority_applied")) == 1


def test_invalid_emergency_is_rejected_without_reordering(system):
    db, tower, store = system
    for name in "ABC":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")

    radar_event(
        db,
        "emergency",
        "bad-event",
        request_id="C",
        aircraft_id="C",
        reason="low_fuel",
    )
    run_cycle(db, tower)

    assert queue(tower) == ["A", "B", "C"]
    rejected, = messages(db, Team.RADAR, "tower_r3_rejected")
    assert rejected.metadata["source_message_id"] > 0
    assert not messages(db, Team.COMMAND, "emergency")


def test_r3_service_keeps_existing_r2_conflict_behavior(system):
    db, tower, store = system
    for name in "ABC":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")

    radar_event(
        db,
        "conflict",
        "delay-C",
        request_id="C",
        aircraft_id="C",
        reason="delay_2h",
        emergency=False,
    )
    run_cycle(db, tower)

    assert queue(tower) == ["A", "C", "B"]
    conflict, = messages(db, Team.COMMAND, "conflict")
    assert conflict.metadata["severity"] == 2


def test_airborne_report_without_request_survives_restart_and_resolution(system):
    db, tower, store = system
    plane(store, "A")
    tower.request_runway("A", "A", "JFK", "landing")
    store.create(AircraftState("B", 40, -73, "Airborne", 500,
                               START.strftime("%Y-%m-%dT%H:%M:%S")))
    db.send_message(Team.RADAR, Team.TOWER, "B emergency", message_type="emergency",
                    metadata={"schema_version": 1, "event_id": "prelanding", "aircraft_id": "B",
                              "reason": "sick_passenger"})
    run_cycle(db, tower)
    assert queue(tower) == ["A"]
    alert, = messages(db, Team.COMMAND, "emergency")
    action, = messages(db, Team.RADAR, "emergency_priority_applied")
    assert alert.metadata["severity"] == 0
    assert alert.metadata["request_id"] is action.metadata["request_id"] is None
    assert not messages(db, Team.COMMAND, "emergency_resolved")
    radar_event(db, "emergency_resolved", "prelanding", aircraft_id="B",
                reason="sick_passenger", timestamp=(START + timedelta(seconds=1)).isoformat())
    run_cycle(db, tower)
    assert len(messages(db, Team.COMMAND, "emergency_resolved")) == 1
    with closing(create_database(db.connection.execute("PRAGMA database_list").fetchone()["file"])) as reopened:
        restarted = TowerR3Service(reopened, clock=lambda: START.timestamp())
        assert restarted.request_runway("land-B", "B", "JFK", "landing")["queue_position"] == 1
        assert queue(restarted) == ["B", "A"]


def test_latest_distinct_emergency_wins_and_ordinary_conflicts_stay_behind(system):
    db, tower, store = system
    for name in "ABCDE":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")
    radar_event(db, "emergency", "first", aircraft_id="C", reason="hijacking")
    radar_event(db, "emergency", "second", aircraft_id="D", reason="sick_passenger")
    run_cycle(db, tower)
    assert queue(tower) == list("DCABE")

    radar_event(db, "emergency", "first", aircraft_id="C", reason="hijacking",
                timestamp=(START + timedelta(seconds=1)).isoformat())
    radar_event(db, "conflict", "fuel-E", request_id="E", aircraft_id="E",
                reason="low_fuel", emergency=False)
    radar_event(db, "conflict", "fuel-C", request_id="C", aircraft_id="C",
                reason="low_fuel", emergency=False)
    run_cycle(db, tower)
    assert queue(tower) == list("DCEAB")
    assert len(messages(db, Team.COMMAND, "emergency")) == 2
    assert len(messages(db, Team.COMMAND, "conflict")) == 2

    radar_event(db, "emergency", "third", aircraft_id="C", reason="sick_passenger")
    run_cycle(db, tower)
    assert queue(tower) == list("CDEAB")


def test_demo_emergency_keeps_alert_open_until_matching_confirmation(system):
    db, tower, store = system
    plane(store, "A")
    tower.request_runway("A", "A", "JFK", "landing")
    db.upsert_shared_state("demo:conflict-mode", {"mode": "demo"})
    radar_event(db, "emergency", "demo", request_id="A", aircraft_id="A", reason="hijacking")
    run_cycle(db, tower)
    action, = messages(db, Team.RADAR, "emergency_priority_applied")
    assert action.metadata["radar_ready_at"] == START.timestamp() + 5
    assert messages(db, Team.COMMAND, "emergency")[0].id < action.id
    db.upsert_shared_state("demo:conflict-mode", {"mode": "normal"})
    for seconds, reason in [(4, "hijacking"), (5, "sick_passenger"), (5, "hijacking"), (6, "hijacking")]:
        radar_event(db, "emergency_resolved", "demo", request_id="A", aircraft_id="A", reason=reason,
                    timestamp=(START + timedelta(seconds=seconds)).isoformat())
        run_cycle(db, tower)
        assert len(messages(db, Team.COMMAND, "emergency_resolved")) == int(seconds >= 5 and reason == "hijacking")
    assert len(messages(db, Team.RADAR, "tower_r3_rejected")) == 2


def test_emergency_does_not_interrupt_existing_clearance(system):
    db, tower, store = system
    for name in "AB":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")
    tower.airports.update_runway_status("JFK", "R1", True)
    tower.promote_queue("JFK")
    before = tower.get_decision("A")
    deadline = tower.release_eligible_at("A")
    radar_event(db, "emergency", "queued-B", aircraft_id="B", reason="hijacking")
    radar_event(db, "emergency", "cleared-A", aircraft_id="A", reason="sick_passenger")
    run_cycle(db, tower)
    assert queue(tower) == ["B"]
    assert tower.get_decision("A") == before
    assert tower.release_eligible_at("A") == deadline == START.timestamp() + 30
    assert len(messages(db, Team.COMMAND, "emergency")) == 2

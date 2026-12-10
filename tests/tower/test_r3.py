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


def emergency(db, name, event_id, reason="hijacking", request_id=None):
    radar_event(db, "emergency", event_id, request_id=request_id or name,
                aircraft_id=name, reason=reason)


def queued_abc(tower, store):
    for name in "ABC":
        plane(store, name)
        tower.request_runway(name, name, "JFK", "landing")


def test_later_emergency_and_conflicts_stay_behind_earlier_emergencies(system):
    db, tower, store = system
    queued_abc(tower, store)
    emergency(db, "B", "first")
    emergency(db, "C", "second", reason="sick_passenger")
    run_cycle(db, tower)
    assert queue(tower) == ["B", "C", "A"]
    for name in ("A", "C"):
        radar_event(db, "conflict", "fuel-" + name, request_id=name, aircraft_id=name,
                    reason="low_fuel", emergency=False)
    run_cycle(db, tower)
    assert queue(tower) == ["B", "C", "A"]


def test_emergency_without_a_runway_request_still_alerts(system):
    db, tower, store = system
    plane(store, "Z")
    emergency(db, "Z", "unrequested", request_id="no-request")
    run_cycle(db, tower)
    alert, = messages(db, Team.COMMAND, "emergency")
    assert (alert.metadata["aircraft_id"], alert.metadata["severity"]) == ("Z", 0)
    assert not messages(db, Team.RADAR, "tower_r3_rejected")

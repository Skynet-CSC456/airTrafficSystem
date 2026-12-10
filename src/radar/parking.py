"""REQ-RAD-007: the parking stands where Radar parks aircraft after landing."""

from __future__ import annotations

from src.radar.aircraft import AircraftState

# Parking stands (latitude, longitude): a column on the east side of the airport,
# clear of the runways drawn on the Command map.
PARKING_STANDS = (
    (40.6463, -73.7711),
    (40.6438, -73.7711),
    (40.6413, -73.7711),
    (40.6388, -73.7711),
    (40.6363, -73.7711),
)


def next_parking_stand(aircraft: list[AircraftState], aircraft_id: str) -> tuple[float, float]:
    """First stand no other aircraft is on; when all are taken, the last stand is shared."""
    occupied = {(plane.latitude, plane.longitude) for plane in aircraft if plane.id != aircraft_id}
    return next((stand for stand in PARKING_STANDS if stand not in occupied), PARKING_STANDS[-1])

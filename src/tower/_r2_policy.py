"""Classroom traffic sequencing rules from Session 10, slides 30 and 32."""

from dataclasses import replace
from datetime import datetime, timezone
from math import isclose

DELAY_ADVANCES = {'delay_2h': 1, 'delay_4h': 2, 'low_fuel': 3}
SEPARATION_DEGREES = 0.1
RUNWAY_DELAY_SECONDS = 30


def advance_in_queue(request_ids, request_id, positions, *, floor=0):
    """Move only the named request, preserving the other requests' relative order.

    ``floor`` is the first index it may take (the places ahead are for emergencies).
    """
    ordered = list(request_ids)
    index = ordered.index(request_id)
    ordered.pop(index)
    ordered.insert(max(floor, index - positions), request_id)
    return ordered


def move_to_emergency_front(request_ids, request_id, emergency_ids):
    """REQ-TWR-013: top of the queue, behind only emergencies declared earlier."""
    ordered = [item for item in request_ids if item != request_id]
    ordered.insert(sum(item in emergency_ids for item in ordered), request_id)
    return ordered


def separation(left, right):
    """Return the two angular differences; longitude wraps at the antimeridian."""
    latitude = abs(left.latitude - right.latitude)
    longitude_delta = abs(left.longitude - right.longitude)
    longitude = min(longitude_delta, 360 - longitude_delta)
    return latitude, longitude


def unsafe_separation(left, right):
    """Both axes must be below the threshold for separation to be unsafe."""
    distance = max(separation(left, right))
    # Float subtraction and antimeridian wrapping can round an exact boundary down.
    return distance < SEPARATION_DEGREES and not isclose(
        distance, SEPARATION_DEGREES, rel_tol=0, abs_tol=1e-13
    )


def current_airborne(aircraft, now, max_track_age_seconds):
    if aircraft is None or aircraft.altitude <= 0 or aircraft.status == 'Parked':
        return False
    observed = datetime.fromisoformat(aircraft.timestamp).replace(tzinfo=timezone.utc).timestamp()
    age = now - observed
    return max_track_age_seconds is None or 0 <= age <= max_track_age_seconds


def corrective_target(moving, traffic):
    """Select a legal signed shift that leaves the target clear of observed traffic."""
    directions = ((1, 1), (1, -1), (-1, 1), (-1, -1),
                  (1, 0), (-1, 0), (0, 1), (0, -1))
    for steps in range(1, 4):
        distance = round(SEPARATION_DEGREES * steps, 10)
        for north, east in directions:
            latitude_step, longitude_step = north * distance, east * distance
            latitude = moving.latitude + latitude_step
            if not -90 <= latitude <= 90:
                continue
            longitude = moving.longitude + longitude_step
            if longitude >= 180:
                longitude -= 360
            elif longitude < -180:
                longitude += 360
            candidate = replace(moving, latitude=latitude, longitude=longitude)
            if all(other.id == moving.id or not unsafe_separation(candidate, other) for other in traffic):
                return {'latitude': latitude, 'longitude': longitude,
                        'latitude_step': latitude_step, 'longitude_step': longitude_step}
    return None

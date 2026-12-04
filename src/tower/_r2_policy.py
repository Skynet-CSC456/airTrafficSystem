"""Classroom traffic sequencing rules from Session 10, slides 30 and 32."""

from dataclasses import replace
from datetime import datetime, timezone

DELAY_ADVANCES = {'delay_2h': 1, 'delay_4h': 2, 'low_fuel': 3}
SEPARATION_DEGREES = 0.1
# Match the 13-unit Radar rings displayed in the SVG map. Two ring edges touch
# when their projected center distance is 26 viewBox units.
RING_RADIUS_VIEWBOX = 13
RING_DIAMETER_VIEWBOX = RING_RADIUS_VIEWBOX * 2
VIEWPORT_WIDTH_VIEWBOX = 1000
VIEWPORT_HEIGHT_VIEWBOX = 600
RUNWAY_DELAY_SECONDS = 30


def advance_in_queue(request_ids, request_id, positions):
    """Move only the named request, preserving the other requests' relative order."""
    ordered = list(request_ids)
    index = ordered.index(request_id)
    ordered.pop(index)
    ordered.insert(max(0, index - positions), request_id)
    return ordered


def separation(left, right):
    """Return the two angular differences; longitude wraps at the antimeridian."""
    latitude = abs(left.latitude - right.latitude)
    longitude_delta = abs(left.longitude - right.longitude)
    longitude = min(longitude_delta, 360 - longitude_delta)
    return latitude, longitude


def unsafe_separation(left, right):
    """Unsafe only when the two displayed 13-unit red rings touch or overlap."""
    from src.shared.geometry import GEOMETRY

    viewport = GEOMETRY['viewport']
    latitude_delta = abs(left.latitude - right.latitude)
    longitude_delta = abs(left.longitude - right.longitude)
    longitude_delta = min(longitude_delta, 360 - longitude_delta)
    longitude_x = longitude_delta / (viewport['east'] - viewport['west']) * VIEWPORT_WIDTH_VIEWBOX
    latitude_y = latitude_delta / (viewport['north'] - viewport['south']) * VIEWPORT_HEIGHT_VIEWBOX
    projected_distance = (longitude_x * longitude_x + latitude_y * latitude_y) ** 0.5
    return projected_distance <= RING_DIAMETER_VIEWBOX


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

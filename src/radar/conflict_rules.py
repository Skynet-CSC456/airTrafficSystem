"""REQ-RAD-008: the rules for when an aircraft is in a non-emergency conflict.

- late by 2 hours or more  -> ``delay_2h``
- late by 4 hours or more  -> ``delay_4h`` (replaces delay_2h: one lateness conflict that escalates)
- fuel below LOW_FUEL_PERCENT -> ``low_fuel``
- a declared emergency -> ``hijacking`` or ``sick_passenger`` (REQ-TWR-013)

Sending conflicts to Tower and handling its replies is in conflicts.py.
"""

from __future__ import annotations

from src.radar.aircraft import EMERGENCY_TYPES, AircraftState

DELAY_2H = "delay_2h"
DELAY_4H = "delay_4h"
LOW_FUEL = "low_fuel"
LOW_FUEL_PERCENT = 25  # below this, the aircraft is low on fuel (non-emergency)


def detect_conflicts(aircraft: AircraftState) -> list[str]:
    """Conflict reasons for one aircraft's reported state (unreported values raise none)."""
    reasons = []
    if aircraft.emergency_type in EMERGENCY_TYPES:
        reasons.append(aircraft.emergency_type)
    if aircraft.delay_hours is not None:
        if aircraft.delay_hours >= 4:
            reasons.append(DELAY_4H)
        elif aircraft.delay_hours >= 2:
            reasons.append(DELAY_2H)
    if aircraft.fuel_percent is not None and aircraft.fuel_percent < LOW_FUEL_PERCENT:
        reasons.append(LOW_FUEL)
    return reasons

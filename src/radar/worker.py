"""Radar's background work: one pass over everything Radar does on its own.

The terminal demo (messaging_demo.py) runs ``radar_tick`` every second.
"""

from __future__ import annotations

from src.db import MessageDatabase
from src.radar.conflicts import process_conflict_resolutions, send_conflict_signals
from src.radar.emergencies import process_emergency_actions
from src.radar.messaging import process_tower_decisions
from src.radar.runway_operations import complete_runway_operations
from src.radar.separation import process_unsafe_separation


def radar_tick(db: MessageDatabase) -> list[tuple[str, str]]:
    """One pass of Radar's background work, run every second by the demo.

    Handle Tower's messages first (runway decisions, resolved or rejected
    conflicts, unsafe-separation moves), then finish due runway operations
    (REQ-RAD-007) and finally signal any open conflicts (REQ-RAD-008).
    Returns the runway operations finished.
    """
    process_tower_decisions(db)
    process_conflict_resolutions(db)
    process_emergency_actions(db)
    process_unsafe_separation(db)
    finished = complete_runway_operations(db)
    send_conflict_signals(db)
    return finished

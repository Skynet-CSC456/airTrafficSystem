"""Shared setting for the demonstration-only Radar processing delay."""

MODE_KEY = 'demo:conflict-mode'
DEMO_DELAY_SECONDS = 5


def conflict_mode(db):
    row = db.get_shared_state(MODE_KEY)
    return row['payload']['mode'] if row else 'normal'

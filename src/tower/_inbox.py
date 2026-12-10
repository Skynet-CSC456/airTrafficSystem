"""Once-only consumption of Radar's messages to Tower, shared by every Tower worker."""

from src.db import Team
from src.tower.airport import current_timestamp


def drain_inbox(db, message_types, handle, *, limit):
    """Pass up to ``limit`` unprocessed Radar messages to ``handle``, oldest first.

    Each message is handled and acknowledged in one transaction, so a failure
    that ``handle`` lets propagate leaves it unprocessed for retry. Returns what
    ``handle`` returned for each message.
    """
    placeholders = ",".join("?" for _ in message_types)
    results = []
    for _ in range(limit):
        with db.transaction():
            row = db.connection.execute(
                f"""SELECT id FROM messages AS m
                WHERE sender_team='radar' AND recipient_team='tower'
                AND message_type IN ({placeholders}) AND NOT EXISTS (
                    SELECT 1 FROM tower_processed_messages WHERE message_id=m.id)
                ORDER BY id LIMIT 1""",
                tuple(message_types),
            ).fetchone()
            if row is None:
                break
            message = db.receive_messages(Team.TOWER, message_id=row["id"], limit=1)[0]
            results.append(handle(message))
            _acknowledge(db, message.id)
    return results


def _acknowledge(db, message_id):
    db.connection.execute(
        "INSERT INTO tower_processed_messages VALUES (?,?)", (message_id, current_timestamp())
    )
    db.connection.execute(
        "UPDATE messages SET read_at=CURRENT_TIMESTAMP WHERE id=?", (message_id,)
    )

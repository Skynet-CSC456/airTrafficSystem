# REQ-TWR-010 · R2 queue priority

Session 10, slides 32–33. Start with request-arrival FIFO. A supported nonemergency
Radar conflict advances a queued request one place for a two-hour delay, two for
a four-hour delay, or three for low fuel. Tower sends Command a Conflict and
sends Radar `conflict_priority_applied` after handling the queue change. Only
after Radar sends `conflict_resolved` with the matching event ID, request ID,
aircraft ID, and reason does Tower publish Conflict Resolved to Command.
A distinct conflict still gets a lifecycle when the queue is already at its
maximum applicable priority.

The Radar producer should reuse one `event_id` per request, conflict reason,
and episode across one-second repeats. Transport timestamps may change. A
stronger reason needs a new event ID. Other changes to an existing event ID are
invalid. Tower applies an event once transactionally, and uses a persistent
per-request priority limit even if the sender creates new IDs for retries.
A stronger signal grants only the difference from the strongest reason
already applied to that request. This
precedence is a documented implementation decision. The course slides specify
the movement per reason but leave escalation and ties open. Other requests keep
relative order. Allocation still validates compatibility and ownership.

Implementation: `src/tower/r2.py`. Tests: `tests/tower/test_r2.py`.

Normal Mode is the default. Command's Demo Mode sets an eight-second Radar
processing deadline on new priority confirmations and separation instructions.
A mode change affects only new instructions. Queue advancement and runway hold
timing are independent of this setting. Reset Demo clears deferred work and
returns to Normal Mode.

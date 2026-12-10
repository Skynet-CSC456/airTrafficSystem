# REQ-TWR-013 · R3 emergency priority

An aircraft with a declared emergency gets top priority: Tower moves its queued
landing request to the top of the queue. The messages follow the same workflow
as Conflict messages (REQ-RAD-008, REQ-TWR-010).

## Acceptance criteria

- Radar records `emergency` on the aircraft. While its landing request is queued,
  Radar sends a version-1 `conflict` message with `reason=emergency` and
  `emergency=true`. Tower rejects a message whose flag and reason disagree.
- Tower moves the request to the top of the queue. Several emergencies keep the
  order in which Tower received them. Other requests keep their relative order,
  and a later nonemergency priority never passes an emergency.
- Tower sends Command a Conflict message with content `Emergency` and severity 1,
  and sends Radar `conflict_priority_applied`. After Radar's `conflict_resolved`,
  Tower sends Command Conflict Resolved.
- The top place does not preempt a runway already assigned to another aircraft.
- Withdrawing the emergency on the aircraft does not move a request back down.
- Departure requests are not signalled, as for other conflicts.

Implementation: `src/tower/r2.py`, `src/radar/conflicts.py`. Tests:
`tests/tower/test_r2.py`, `tests/radar/test_conflicts.py`.

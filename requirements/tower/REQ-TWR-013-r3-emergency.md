# REQ-TWR-013 · R3 emergency priority

An aircraft with a declared emergency gets top priority: Tower moves its queued
runway request to the top of the queue. The messages follow the same workflow
as Conflict messages (REQ-RAD-008, REQ-TWR-010).

## Acceptance criteria

- Radar records `emergency` on the aircraft and sends a version-1 `conflict`
  message with `reason=emergency` and `emergency=true`, whether or not the
  aircraft is queued. With no runway request, `request_id` is `no-request`.
  While a request is unanswered, Radar waits for Tower's answer. Tower rejects a message whose flag and reason disagree.
- Tower moves the request to the top of the queue. Several emergencies keep the
  order in which Tower received them. Other requests keep their relative order,
  and a later nonemergency priority never passes an emergency.
- Tower sends Command a Conflict message with content `Emergency` and severity 0,
  and sends Radar `conflict_priority_applied`. After Radar's `conflict_resolved`,
  Tower sends Command Conflict Resolved.
- The top place does not preempt a runway already assigned to another aircraft.
- Withdrawing the emergency on the aircraft does not move a request back down.
- A queued departure moves to the top like a queued landing. An aircraft that is
  not queued is alerted without any queue change.
- A new runway request for an aircraft still in an emergency is signalled again.

Implementation: `src/tower/r2.py`, `src/radar/conflicts.py`. Tests:
`tests/tower/test_r2.py`, `tests/radar/test_conflicts.py`.

# REQ-TWR-013 · R3 emergency priority

Final Project slides 4–6. Tower shall handle Radar emergency signals using the
same alert lifecycle as Conflict messages.

- Supported emergency reasons are `hijacking` and `sick_passenger`.
- When Radar sends an `emergency` for an aircraft with a queued runway request,
  Tower sends Command an Emergency alert with severity 0.
- Tower immediately moves that request to the top of the airport queue while
  preserving the relative order of the other queued requests.
- Tower sends Radar `emergency_priority_applied` after the queue action.
- The Command alert remains active until Radar sends the matching
  `emergency_resolved` message.
- Tower then sends Command `emergency_resolved` with severity 0.
- Repeated delivery of the same emergency event ID is idempotent.

Implementation: `src/tower/r3.py`.
Protocol: `src/tower/_r3_protocol.py`.
Tests: `tests/tower/test_r3.py`.

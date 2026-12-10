# REQ-TWR-013 · R3 emergency priority

Final Project slides 4–6. Tower shall handle Radar emergency signals using the
same alert lifecycle as Conflict messages.

- Supported emergency reasons are `hijacking` and `sick_passenger`.
- Aircraft carry `emergency_type` (`none`, `hijacking` or `sick_passenger`),
  set from the web app.
- Radar sends `emergency` once per second until Tower applies it, whether or not
  the aircraft is queued. With no runway request, `request_id` is `no-request`.
  While a request is unanswered, Radar waits for Tower's answer.
- Tower sends Command an Emergency alert with severity 0.
- Tower moves a queued request to the top of the airport queue. Several
  emergencies keep the order Tower received them, normal conflicts never pass
  an emergency, and the other requests keep their relative order.
- Radar sends `emergency_resolved` once Tower reports the priority applied, the
  same workflow as Conflict messages.
- Tower sends Radar `emergency_priority_applied` after the queue action.
- The Command alert remains active until Radar sends the matching
  `emergency_resolved` message.
- Tower then sends Command `emergency_resolved` with severity 0.
- Repeated delivery of the same emergency event ID is idempotent.

Implementation: `src/tower/r3.py`.
Protocol: `src/tower/_r3_protocol.py`.
Radar: `src/radar/conflicts.py`.
Tests: `tests/tower/test_r3.py`, `tests/radar/test_conflicts.py`.

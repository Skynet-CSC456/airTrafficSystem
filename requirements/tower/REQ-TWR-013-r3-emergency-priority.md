# REQ-TWR-013 · R3 emergency priority

Final Project slides 4–6. Tower shall handle Radar emergency signals using the
same alert lifecycle as Conflict messages.

- Supported emergency reasons are `hijacking` and `sick_passenger`.
- Tower immediately sends Command an Emergency alert at severity 0 for an
  Airborne or Landing aircraft. Version 1 reports may omit the landing request
  ID and timestamp. Tower uses the stored message timestamp when omitted.
- Tower persists aircraft-level priority before a landing request exists and
  consumes it when a landing clearance is assigned. Confirmation of the
  priority action does not consume that priority.
- Queued landing emergencies precede ordinary requests. Both reasons have
  equal priority, with the most recently received distinct event first.
  Other requests keep their relative order. Ordinary R2 priority stays within
  the ordinary portion of the existing queue. Existing clearances are retained.
- Tower sends Radar `emergency_priority_applied` after recording or applying
  priority. In Demo Mode it includes a five-second `radar_ready_at` deadline.
  Radar echoes the action's event ID, aircraft ID, reason, and request ID
  (possibly null) in `emergency_resolved` with its UTC confirmation timestamp.
- The Command alert remains active until Radar sends the matching
  `emergency_resolved` message.
- Tower then sends Command `emergency_resolved` with severity 0.
- Repeated delivery of the same emergency event ID is idempotent.

Implementation: `src/tower/r3.py`.
Protocol: `src/tower/_r3_protocol.py`. Queue: `src/tower/_r3_store.py`.
Tests: `tests/tower/test_r3.py`.

In the integrated Command application, an explicit emergency declaration also
submits one landing request through Radar when no active landing request
exists. A declaration on an already queued or cleared aircraft reuses its
request. Ordinary Airborne creation leaves landing under operator control.
The Command alert acknowledgment only affects notification playback.

# REQ-TWR-011 · R2 classroom separation

Session 10, slides 30–31 and 34–35. Detect unsafe separation from real Radar tracks.
The classroom separation threshold is 0.1 degrees in longitude or latitude.
Emit Unsafe Separation and Unsafe Separation Resolved to Command, at severity 1.
The slides also call for an instruction with target coordinates to Radar and for
Radar to report resolution.

The detector interprets at least 0.1 degrees on either axis as safe, uses the
shorter longitude arc, and compares current airborne tracks. A track-age limit
can be supplied by the classroom operator. The slides give no vertical
threshold, maximum track age, or maneuver selection rule. Tower tests diagonal
and axial 0.1-degree targets first, then offers bounded 0.2- and 0.3-degree
targets when nearby traffic blocks the shorter moves. It wraps longitude at the
antimeridian and checks latitude bounds, observed traffic and pending targets.

Tower reconsiders active pairs as tracks and instructions change. It waits
while either track has a current instruction. Radar rejects stale or unusable
instructions with their correction ID. Tower allows at most two attempts per aircraft and
observation in a pair. If neither aircraft can move safely or the retry limit
is reached, the alert stays active and fresh observations can make it eligible
again.
Tower issues corrections automatically and never writes aircraft coordinates.
Operator acknowledgment only affects the Command notification. A matching
Radar confirmation and a newer persisted track at the instructed position are
required to clear an alert. Tower checks each affected pair independently
against the current Radar tracks, so one move can resolve multiple alerts without
sharing their conflict IDs. Each resolution carries the correcting instruction ID.
A reported completed departure leaves active separation tracking even while
Tower holds its runway. A confirmed landing with a parked Radar track also removes the pair from
active separation. Tower ends these alerts as lifecycle events and preserves
their history without publishing a correction resolution.

Implementation: `src/tower/r2.py`. Tests: `tests/tower/test_r2.py`.

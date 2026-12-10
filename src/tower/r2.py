"""Tower R2 service for the classroom simulation."""

import json
import math
from dataclasses import replace
from datetime import datetime, timezone
from itertools import combinations
from time import time
from uuid import uuid4

from src.db import Team
from src.tower._request_protocol import NO_REQUEST, send_r2_message
from src.tower._r2_policy import (
    DELAY_ADVANCES, RUNWAY_DELAY_SECONDS, advance_in_queue, current_airborne,
    corrective_target, move_to_emergency_front, separation, unsafe_separation,
)
from src.tower._r2_store import R2RequestStore
from src.tower.occupancy import OccupancyTowerService


class TowerR2Service(OccupancyTowerService):
    """Enable priority and timed completion on the existing allocator."""

    _request_store_class = R2RequestStore

    def __init__(self, db, *, clock=time, max_track_age_seconds=None):
        if max_track_age_seconds is not None and (
            not math.isfinite(max_track_age_seconds) or max_track_age_seconds <= 0
        ):
            raise ValueError('Maximum track age must be positive and finite')
        super().__init__(db)
        self._clock = clock
        self._max_track_age = max_track_age_seconds
        with db.transaction():
            self._requests.initialize()

    def _save(self, row, outcome, *, runway_id=None, reason=None):
        result = super()._save(row, outcome, runway_id=runway_id, reason=reason)
        if outcome == 'cleared':
            self._requests.set_release_deadline(row['request_id'], self._clock() + RUNWAY_DELAY_SECONDS)
        return result

    def release_eligible_at(self, request_id):
        """Unix timestamp of the earliest eligible completion for an R2 assignment."""
        return self._requests.release_deadline(request_id)

    def pending_release_deadlines(self):
        return self._requests.pending_release_deadlines()

    def _matches_completion(self, decision):
        aircraft = self._aircraft.get(decision['aircraft_id'])
        if aircraft is None:
            return False
        if decision['operation'] == 'landing':
            return aircraft.status == 'Parked' and aircraft.altitude == 0
        return aircraft.status != 'Parked' and aircraft.altitude > 0

    def complete_request(self, request_id):
        """REQ-TWR-012: record confirmation and retain the reservation until eligible."""
        with self._db.transaction():
            decision = self.get_decision(request_id)
            if decision is None or decision['outcome'] != 'cleared':
                return super().complete_request(request_id)
            deadline = self.release_eligible_at(request_id)
            if deadline is None:
                # An assignment made before enabling R2 follows its original contract.
                return super().complete_request(request_id)
            if not self._matches_completion(decision):
                raise ValueError('Radar state must confirm the operation finished')
            self._requests.record_completion(request_id)
            if self._clock() < deadline:
                return decision
            return super().complete_request(request_id)

    def cancel_request(self, request_id, *, reason='Cancelled by operator'):
        with self._db.transaction():
            decision = self.get_decision(request_id)
            deadline = self.release_eligible_at(request_id)
            if decision and decision['outcome'] == 'cleared' and deadline is not None and self._clock() < deadline:
                raise ValueError('Cannot cancel an assigned runway before its release deadline')
            return super().cancel_request(request_id, reason=reason)

    def release_due(self):
        """Complete due, confirmed operations atomically with occupancy and promotion."""
        with self._db.transaction():
            completed = []
            for row in self._requests.releasable(self._clock()):
                request_id = row['request_id']
                if self._matches_completion(self.get_decision(request_id)):
                    completed.append(super().complete_request(request_id))
            return completed

    def _prioritize(self, decision, event):
        """REQ-TWR-010/013: apply a conflict or emergency priority to the real queue."""
        emergency = event['reason'] == 'emergency'
        if not emergency and event['reason'] not in DELAY_ADVANCES:
            raise ValueError('Unknown nonemergency conflict reason')
        queued = decision is not None and decision['outcome'] == 'queued'
        # An emergency is alerted wherever the aircraft is; other conflicts need a queued landing.
        if not emergency and not (queued and decision['operation'] == 'landing'):
            raise ValueError('Conflict priority requires a currently queued request')
        request_id = event['request_id']
        response = {key: event[key] for key in ('event_id', 'request_id', 'aircraft_id', 'reason', 'timestamp')}
        send_r2_message(self._db, Team.COMMAND, 'conflict', 'Emergency' if emergency else 'Conflict',
                        {**response, 'severity': 0 if emergency else 2})
        request_ids = ([row['request_id'] for row in self._requests.queued_rows(decision['airport_id'])]
                       if queued else [])
        emergencies = self._requests.emergency_ids()
        order, advance = None, 0
        if emergency:
            if decision is not None:
                self._requests.mark_emergency(request_id)
            if queued and request_id not in emergencies:
                order = move_to_emergency_front(request_ids, request_id, emergencies)
        else:
            advance = DELAY_ADVANCES[event['reason']]
            change = advance - self._requests.advance_for(request_id)
            # An emergency is already at the front; others stop behind the last emergency.
            if change > 0 and request_id not in emergencies:
                order = advance_in_queue(request_ids, request_id, change,
                                         floor=sum(item in emergencies for item in request_ids))
        if order is not None:
            self._requests.save_order(order, request_id, advance)
            self._promote(decision['airport_id'])
        applied = {**response, 'timestamp': datetime.now(timezone.utc).isoformat()}
        self._db.upsert_shared_state('tower_r2_conflict:' + event['event_id'],
                                     {**applied, 'active': True}, category='tower_r2_conflict')
        send_r2_message(self._db, Team.RADAR, 'conflict_priority_applied', 'Conflict priority applied', applied)

    def _confirm_priority(self, event):
        key = 'tower_r2_conflict:' + event['event_id']
        row = self._db.get_shared_state(key)
        fields = ('event_id', 'request_id', 'aircraft_id', 'reason')
        if row is None or any(row['payload'][field] != event[field] for field in fields):
            raise ValueError('Radar confirmation does not match a Tower priority action')
        pending = row['payload']
        if datetime.fromisoformat(event['timestamp']) < datetime.fromisoformat(pending['timestamp']):
            raise ValueError('Radar confirmation predates the Tower priority action')
        if pending['active']:
            self._db.upsert_shared_state(key, {**pending, 'active': False}, category='tower_r2_conflict')
            send_r2_message(self._db, Team.COMMAND, 'conflict_resolved', 'Conflict Resolved',
                            {**{field: event[field] for field in fields},
                             'timestamp': event['timestamp'],
                             'severity': 0 if event['reason'] == 'emergency' else 2})

    def _confirm_separation(self, event):
        for row in self._db.list_shared_state(category='tower_r2_separation'):
            alert = row['payload']
            order = alert.get('instruction')
            if not order or order['conflict_id'] != event['conflict_id']:
                continue
            aircraft_id = order['aircraft_id']
            if event['event_id'] != f"separation-{order['correction_id']}-{aircraft_id}":
                return
            track = self._aircraft.get(aircraft_id)
            if (track is None or track.timestamp <= order['observed_at']
                    or (track.latitude, track.longitude) != (order['latitude'], order['longitude'])):
                return
            alert.pop('instruction')
            self._db.upsert_shared_state(row['key'], alert, category='tower_r2_separation')
            # A single move may make several pairs safe. Each pair retains its
            # own alert ID and must include the aircraft Radar actually moved.
            self.evaluate_separation(confirmation=order)
            return

    def apply_event(self, event):
        """Apply a decoded event once, even across different SQLite message IDs."""
        with self._db.transaction():
            if event['type'] == 'conflict_resolved':
                self._confirm_priority(event)
                return
            if event['type'] == 'unsafe_separation_resolved':
                self._confirm_separation(event)
                return
            if not self._requests.record_event(event):
                return
            if event['type'] == 'separation_correction_rejected':
                for row in self._db.list_shared_state(category='tower_r2_separation'):
                    alert = row['payload']
                    instruction = alert.get('instruction') or {}
                    if (instruction.get('conflict_id') == event['conflict_id'] and
                            instruction.get('correction_id') == event['correction_id']):
                        alert.pop('instruction')
                        self._db.upsert_shared_state(row['key'], alert, category='tower_r2_separation')
                        break
                return
            decision = self.get_decision(event['request_id'])
            unrequested = (event['type'] == 'conflict' and event['reason'] == 'emergency'
                           and event['request_id'] == NO_REQUEST)
            if not unrequested and (decision is None or decision['aircraft_id'] != event['aircraft_id']):
                raise ValueError('R2 request does not belong to this aircraft')
            if event['type'] == 'conflict':
                self._prioritize(decision, event)
            elif decision['operation'] != event['operation']:
                raise ValueError('Completion operation does not match the assigned request')
            else:
                self.complete_request(event['request_id'])

    def evaluate_separation(self, *, confirmation=None):
        """REQ-TWR-011: evaluate Radar tracks and publish state transitions."""
        with self._db.transaction():
            now = self._clock()
            completed = self._requests.confirmed_aircraft('departure')
            tracks = self._aircraft.list()
            # Radar may retain historical departing tracks or remove them after
            # completion. A currently active track with a reused ID stays eligible.
            departed = completed - {state.id for state in tracks if state.status != 'Departing'}
            landed = self._requests.confirmed_aircraft('landing').intersection(
                state.id for state in tracks if state.status == 'Parked' and state.altitude == 0)
            aircraft = sorted((state for state in tracks if state.id not in departed
                               and current_airborne(state, now, self._max_track_age)),
                              key=lambda state: state.id)
            by_id = {state.id: state for state in aircraft}
            pending = {}
            for row in self._db.list_shared_state(category='tower_r2_separation'):
                previous = row['payload']
                pair = previous['aircraft_ids']
                if previous['active'] and (departed.intersection(pair) or landed.intersection(pair)):
                    previous['active'] = False
                    reason = 'aircraft_departed' if departed.intersection(pair) else 'aircraft_landed'
                    self._db.upsert_shared_state(row['key'], previous, category='tower_r2_separation')
                    send_r2_message(self._db, Team.COMMAND, 'unsafe_separation_ended',
                                    'Unsafe separation alert ended: ' + reason.replace('_', ' '),
                                    {**{key: previous[key] for key in ('conflict_id', 'aircraft_ids', 'severity', 'active')},
                                     'ended_reason': reason})
                order = previous.get('instruction')
                if order and order['aircraft_id'] in by_id:
                    moving = by_id[order['aircraft_id']]
                    if (moving.timestamp == order['observed_at']
                            or (moving.latitude, moving.longitude) == (order['latitude'], order['longitude'])):
                        pending[moving.id] = replace(moving, latitude=order['latitude'],
                                                     longitude=order['longitude'])

            for left, right in combinations(aircraft, 2):
                key = 'tower_r2_separation:' + json.dumps([left.id, right.id])
                existing = self._db.get_shared_state(key)
                alert = existing['payload'] if existing else {}
                if confirmation and confirmation['aircraft_id'] not in (left.id, right.id):
                    continue
                unsafe = unsafe_separation(left, right)
                was_active = alert.get('active', False)
                if not unsafe and (not was_active or not confirmation):
                    continue
                if unsafe and confirmation:
                    continue
                if unsafe and was_active:
                    payload = alert
                else:
                    latitude, longitude = separation(left, right)
                    payload = {
                        'conflict_id': str(uuid4()) if unsafe else alert['conflict_id'],
                        'aircraft_ids': [left.id, right.id], 'latitude_delta_degrees': latitude,
                        'longitude_delta_degrees': longitude,
                        'observation_timestamps': [left.timestamp, right.timestamp],
                        'severity': 1, 'active': unsafe,
                    }
                    if confirmation:
                        payload['correction_id'] = confirmation['correction_id']
                    # Preserve a still-pending instruction until Radar consumes it or
                    # the referenced observation advances.
                    previous_order = alert.get('instruction')
                    if previous_order and previous_order['aircraft_id'] in pending:
                        payload['instruction'] = previous_order
                instruction = None
                if unsafe and left.id not in pending and right.id not in pending:
                    instruction = self._plan_separation_correction(left, right, aircraft, pending, payload)
                if unsafe != was_active:
                    message_type = 'unsafe_separation' if unsafe else 'unsafe_separation_resolved'
                    content = 'Unsafe Separation' if unsafe else 'Unsafe Separation Resolved'
                    public = {key: value for key, value in payload.items() if key != 'correction_attempts'}
                    if not unsafe or instruction is None:
                        public.pop('instruction', None)
                    send_r2_message(self._db, Team.COMMAND, message_type, content, public)
                if unsafe != was_active or instruction is not None:
                    self._db.upsert_shared_state(key, payload, category='tower_r2_separation')

    def _plan_separation_correction(self, left, right, aircraft, pending, alert):
        attempts = alert.setdefault('correction_attempts', {})
        for moving in (right, left):
            previous = attempts.get(moving.id, {})
            count = previous.get('count', 0) if previous.get('observed_at') == moving.timestamp else 0
            if count >= 2:
                continue
            # Other aircraft can still be at either their observed or instructed positions.
            target = corrective_target(moving, [*aircraft, *pending.values()])
            if target is None:
                continue
            instruction = {**target, 'aircraft_id': moving.id, 'correction_id': str(uuid4()),
                           'observed_at': moving.timestamp,
                           'observed_position': {'latitude': moving.latitude, 'longitude': moving.longitude},
                           'aircraft_ids': alert['aircraft_ids'], 'conflict_id': alert['conflict_id']}
            send_r2_message(self._db, Team.RADAR, 'change_position', 'Unsafe Separation', instruction)
            alert['instruction'] = instruction
            attempts[moving.id] = {'observed_at': moving.timestamp, 'count': count + 1}
            pending[moving.id] = replace(moving, latitude=target['latitude'], longitude=target['longitude'])
            return instruction
        return None

import { describe, expect, it } from 'vitest';
import type { Event } from './api';
import { buildCommandAlerts } from './commandAlertModel';

const event = (id: number, message_type: string, metadata: Record<string, unknown>) => ({
  id, message_type, metadata, sender: 'tower', recipient: 'command', status: 'received', sent_at: '',
}) as unknown as Event;

describe('buildCommandAlerts', () => {
  it('ranks Emergency (0) above Unsafe Separation (1) and Conflict (2)', () => {
    const { rows } = buildCommandAlerts([
      event(1, 'emergency', { event_id: 'emergency', aircraft_id: 'A', reason: 'sick_passenger' }),
      event(2, 'unsafe_separation', { conflict_id: 'separation', aircraft_ids: ['B', 'C'] }),
      event(3, 'conflict', { event_id: 'conflict', aircraft_id: 'D', reason: 'low_fuel' }),
    ]);
    expect(rows.map(([id, alert]) => [id, alert.severity])).toEqual(
      [['emergency', 0], ['separation', 1], ['conflict', 2]]);
  });
});

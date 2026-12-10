import type { Event } from './api';

export function buildCommandAlerts(events: Event[]) {
  const closed = new Map<string, { time: string; ended: boolean; detail: string }>();
  const alerts = new Map<string, { event: Event; severity: number; title: string; detail: string }>();
  for (const event of events) {
    const data = event.metadata;
    if (!data || event.sender !== 'tower' || event.recipient !== 'command' || event.status !== 'received') continue;
    const separation = 'conflict_id' in data;
    if (separation) {
      if (event.message_type !== 'unsafe_separation' && event.message_type !== 'unsafe_separation_resolved' &&
          event.message_type !== 'unsafe_separation_ended') continue;
    } else if (!('event_id' in data) ||
      !['conflict', 'conflict_resolved', 'emergency', 'emergency_resolved'].includes(event.message_type)) continue;
    if (!separation && !('event_id' in data)) continue;
    const id = separation ? data.conflict_id : data.event_id;
    const ended = event.message_type === 'unsafe_separation_ended';
    if (ended || event.message_type.endsWith('_resolved')) {
      const detail = ended
        ? (separation && data.ended_reason === 'aircraft_landed' ? 'Aircraft landed' : 'Aircraft departed') + ' · '
        : 'Resolved ';
      if (!closed.has(id)) closed.set(id, { time: event.sent_at, ended, detail });
    } else if (!alerts.has(id)) {
      const detail = separation ? data.aircraft_ids?.join(' and ') ?? '' : `${data.aircraft_id} · ${data.reason.replaceAll('_', ' ')}`;
      const emergency = event.message_type === 'emergency';
      alerts.set(id, {event, severity: emergency ? 0 : separation ? 1 : 2,
        title: separation ? 'Unsafe separation' : emergency ? 'Emergency' : 'Conflict', detail});
    }
  }
  const rows = [...alerts].sort(([a, x], [b, y]) =>
    Number(closed.has(a)) - Number(closed.has(b)) || x.severity - y.severity || y.event.id - x.event.id
  );
  return { rows, closed };
}

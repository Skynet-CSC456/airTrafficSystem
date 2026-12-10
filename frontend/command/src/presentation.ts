/** Read-only human formatting of recorded events and persisted departure facts. */
import type { Aircraft, Event } from './api';
export function showOnMap(aircraft: Aircraft, now: number) {
  return !(aircraft.status === 'Departing' && aircraft.departure_completed_at != null && now >= aircraft.departure_completed_at * 1000 + 3000);
}
export function eventPresentation(event: Event) {
  const metadata = event.metadata;
  const operation = metadata?.operation;
  const title = operation ? operation[0].toUpperCase() + operation.slice(1) : 'Message';
  const outcome = metadata && 'outcome' in metadata ? metadata.outcome : 'requested';
  const runway = metadata && 'runway_id' in metadata && metadata.runway_id ? ` on ${metadata.runway_id}` : '';
  let description = event.content, label = 'Message';
  if (metadata && operation) {
    const id = metadata.aircraft_id;
    label = `${title} ${outcome}`;
    if (outcome === 'completed') description = `${id} completed ${operation}${runway}`;
    else if (outcome === 'cleared') description = `${id} assigned ${metadata.runway_id ?? 'a runway'} for ${operation}`;
    else if (outcome === 'queued') description = `${id} waiting for ${operation}${'queue_position' in metadata && metadata.queue_position ? ` · Queue ${metadata.queue_position}` : ''}`;
    else if (outcome === 'rejected') description = `${id} ${operation} request rejected${'reason' in metadata && metadata.reason ? `: ${metadata.reason}` : ''}`;
    else description = `${id} requested ${operation}`;
  }
  if (metadata && 'conflict_id' in metadata) {
    const pair = metadata.aircraft_ids?.join(' and ');
    const suffix = pair ? ` · ${pair}` : '';
    label = `Separation ${metadata.conflict_id.slice(0, 8)}`;
    if (event.message_type === 'change_position' && event.sender === 'tower') {
      const format = (value: number) => `${Number(value.toFixed(8))}°`;
      const signed = (step: number) => `${step > 0 ? '+' : ''}${format(step)}`;
      const details = [`Correction for ${metadata.aircraft_id}${suffix}`];
      if (metadata.observed_position) {
        const { latitude, longitude } = metadata.observed_position;
        details.push(`Original ${format(latitude)}, ${format(longitude)}`);
      }
      if (metadata.latitude != null && metadata.longitude != null)
        details.push(`Target ${format(metadata.latitude)}, ${format(metadata.longitude)}`);
      if (metadata.latitude_step != null && metadata.longitude_step != null)
        details.push(`Adjustment ${signed(metadata.latitude_step)} latitude, ${signed(metadata.longitude_step)} longitude`);
      description = details.join(' · ');
    } else if (event.message_type === 'unsafe_separation_resolved' && event.sender === 'tower') {
      description = 'Unsafe separation resolved' + suffix;
    } else if (event.message_type === 'unsafe_separation' && event.sender === 'tower') {
      description = 'Unsafe separation detected' + suffix;
    }
  }
  if (metadata && 'event_id' in metadata && !('conflict_id' in metadata)) {
    const before = metadata.previous_queue_position;
    const after = metadata.new_queue_position;
    const advanced = metadata.positions_advanced;
    label = `Ref ${metadata.event_id.slice(-8)}`;
    if (typeof metadata.reason === 'string' &&
        (event.message_type === 'emergency' || event.message_type === 'emergency_priority_applied' ||
         event.message_type === 'emergency_resolved')) {
      const reason = metadata.reason.replaceAll('_', ' ');
      if (event.message_type === 'emergency') description = `${metadata.aircraft_id} reported an emergency · ${reason}`;
      if (event.message_type === 'emergency_priority_applied') description = `${metadata.aircraft_id} received emergency landing priority · ${reason}`;
      if (event.message_type === 'emergency_resolved') description = `${metadata.aircraft_id} emergency priority confirmed · ${reason}`;
    }
    if (event.sender === 'tower' && event.recipient === 'command' && event.message_type === 'conflict_resolved' &&
        typeof metadata.reason === 'string' && before != null && after != null && advanced != null &&
        advanced > 0 && before - after === advanced) {
      description = `${metadata.aircraft_id} moved from position ${before} → ${after} · Advanced ${advanced} due to ${metadata.reason.replaceAll('_', ' ')}`;
    }
  }
  // Existing SQLite created_at values without an offset are UTC, not browser local.
  const timestamp = /(?:Z|[+-]\d{2}:\d{2})$/.test(event.sent_at) ? event.sent_at : event.sent_at + 'Z';
  const date = new Date(timestamp);
  const time = Number.isNaN(date.getTime()) ? 'Time unavailable' : date.toLocaleTimeString(undefined, { hour:'numeric', minute:'2-digit', second:'2-digit' });
  const team = (value: string) => value[0].toUpperCase()+value.slice(1);
  return { description, label, time, direction: `${team(event.sender)} → ${team(event.recipient)}`, status: event.status[0].toUpperCase()+event.status.slice(1) };
}

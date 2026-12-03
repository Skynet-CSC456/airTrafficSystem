import { useState } from 'react';
import type { Event } from '../api';

export function CommandAlerts({ events }: { events: Event[] }) {
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set());
  const resolved = new Map<string, string>();
  const alerts = new Map<string, { event: Event; severity: number; detail: string }>();
  for (const event of events) {
    const data = event.metadata;
    if (!data || event.sender !== 'tower' || event.recipient !== 'command' || event.status !== 'received') continue;
    const separation = 'conflict_id' in data;
    if (!separation && !('event_id' in data)) continue;
    const id = separation ? data.conflict_id : data.event_id;
    if (event.message_type.endsWith('_resolved')) {
      if (!resolved.has(id)) resolved.set(id, event.sent_at);
    } else if (!alerts.has(id)) {
      const detail = separation ? data.aircraft_ids?.join(' and ') ?? '' : `${data.aircraft_id} · ${data.reason.replaceAll('_', ' ')}`;
      alerts.set(id, {event, severity: separation ? 1 : 2, detail});
    }
  }
  const rows = [...alerts].sort(([a, x], [b, y]) =>
    Number(resolved.has(a)) - Number(resolved.has(b)) || x.severity - y.severity || y.event.id - x.event.id
  );
  return <section className="panel" aria-labelledby="command-alerts">
    <h2 id="command-alerts">Command alerts</h2>
    {!rows.length && <p className="empty">No Tower alerts received.</p>}
    <ul className="command-alert-list">{rows.map(([id, alert]) => <li key={id}
      className={`command-alert severity-${alert.severity}${resolved.has(id) ? ' resolved' : ''}`}>
      <div className="panel-heading">
        <strong>Severity {alert.severity} · {alert.severity === 1 ? 'Unsafe separation' : 'Conflict'}</strong>
        <span className="tag">{resolved.has(id) ? 'Resolved' : 'Active'}</span>
      </div>
      <p>{alert.detail}</p>
      <small title={id}>{alert.event.sent_at} · Ref {id.slice(0, 8)}</small>
      {resolved.has(id) && <p>Resolved {resolved.get(id)}</p>}
      <button className="secondary" type="button" disabled={acknowledged.has(id)}
        onClick={() => setAcknowledged(previous => new Set(previous).add(id))}>
        {acknowledged.has(id) ? 'Acknowledged locally' : 'Acknowledge alert'}
      </button>
    </li>)}</ul>
  </section>;
}

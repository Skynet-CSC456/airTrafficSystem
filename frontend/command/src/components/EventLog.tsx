import type { Event } from '../api';
import { eventPresentation } from '../presentation';

function EventEntry({ event }: { event: Event }) {
  const text = eventPresentation(event);
  return <article className="event"><div><strong>{text.direction}</strong><span className={'tag event-status ' + event.status}>{text.status}</span></div>
    <p>{text.description}</p><small>{text.time} · {text.label}</small>
    {event.receipt?.error && <p role="alert">{event.receipt.error}</p>}
  </article>;
}

export function EventLog({ events }: { events: Event[] }) {
  const rows: { key: string; entries: Event[] }[] = [];
  const repeats = new Map<string, Event[]>();
  for (const event of [...events].reverse()) {
    const data = event.metadata;
    if (event.sender === 'radar' && event.recipient === 'tower' && event.message_type === 'conflict' &&
        data && 'event_id' in data && !event.receipt?.error) {
      const key = JSON.stringify([data.event_id, data.aircraft_id, data.request_id, data.reason, event.status]);
      const group = repeats.get(key);
      if (group) {
        group.push(event);
        continue;
      }
      const groupEvents = [event];
      repeats.set(key, groupEvents);
      rows.push({ key: `conflict:${key}`, entries: groupEvents });
    } else {
      rows.push({ key: String(event.id), entries: [event] });
    }
  }
  return <section className="panel"><div className="panel-heading"><div><span className="eyebrow">LIVE SUBSYSTEM TRAFFIC</span><h2>Live event log</h2></div><span>{events.length} EVENTS</span></div><div className="event-scroll">{rows.map(({ key, entries: [event, ...older] }) => older.length
    ? <div key={key}><EventEntry event={event}/><details className="event"><summary>{older.length} earlier {older.length === 1 ? 'report' : 'reports'} for this conflict</summary>
        {older.map(item => <EventEntry key={item.id} event={item}/>)}
      </details></div>
    : <EventEntry key={key} event={event}/>)}
    {!events.length && <p className="empty">No traffic yet. Send a landing or departure request.</p>}
  </div></section>;
}

import { useEffect, useRef, useState } from 'react';
import { api, type Event } from '../api';

export function CommandAlerts({ events, compact = false, acknowledgedAlerts }: { events: Event[]; compact?: boolean; acknowledgedAlerts?: string[] }) {
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set(acknowledgedAlerts ?? []));
  const [soundEnabled, setSoundEnabled] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => setAcknowledged(new Set(acknowledgedAlerts ?? [])), [acknowledgedAlerts]);

  useEffect(() => {
    if (compact) return;
    const unlock = (event: globalThis.Event) => {
      if (event.target instanceof Element && event.target.closest('.alert-sound-toggle')) return;
      setSoundEnabled(true);
    };
    window.addEventListener('pointerdown', unlock, { once: true });
    window.addEventListener('keydown', unlock, { once: true });
    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, [compact]);

  useEffect(() => {
    if (!compact && !audioRef.current) {
      const audio = new Audio('/radar_sound/radar_sound.mp3');
      audio.loop = true;
      audio.preload = 'auto';
      audioRef.current = audio;
    }
  }, [compact]);

  const closed = new Map<string, { time: string; ended: boolean; detail: string }>();
  const alerts = new Map<string, { event: Event; severity: number; detail: string }>();
  for (const event of events) {
    const data = event.metadata;
    if (!data || event.sender !== 'tower' || event.recipient !== 'command' || event.status !== 'received') continue;
    const separation = 'conflict_id' in data;
    if (separation) {
      if (event.message_type !== 'unsafe_separation' && event.message_type !== 'unsafe_separation_resolved' &&
          event.message_type !== 'unsafe_separation_ended') continue;
    } else if (!('event_id' in data) ||
      (event.message_type !== 'emergency' && event.message_type !== 'conflict' && event.message_type !== 'conflict_resolved')) continue;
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
      alerts.set(id, {event, severity: event.message_type === 'emergency' ? 0 : separation ? 1 : 2, detail});
    }
  }
  const rows = [...alerts].sort(([a, x], [b, y]) =>
    Number(closed.has(a)) - Number(closed.has(b)) || x.severity - y.severity || y.event.id - x.event.id
  );

  const shouldPlay = !compact && soundEnabled &&
    rows.some(([id]) => !closed.has(id) && !acknowledged.has(id));

  useEffect(() => {
    if (compact) return;
    const audio = audioRef.current;
    if (!audio) return;
    if (!shouldPlay) return;
    void audio.play().catch(() => undefined);
    return () => {
      audio.pause();
      audio.currentTime = 0;
    };
  }, [compact, shouldPlay]);
  if (compact) {
    const activeRows = rows.filter(([id]) => !closed.has(id));
    return <div className="heading-alert" aria-live="polite">
      {activeRows.length === 0
        ? <span className="heading-alert-clear">No active alerts</span>
        : activeRows.slice(0, 2).map(([id, alert]) => <div className={`heading-alert-item severity-${alert.severity}`} key={id}>
            <strong>{alert.severity === 0 ? 'Emergency' : alert.severity === 1 ? 'Unsafe separation' : 'Conflict'}</strong>
            <span>{alert.detail}</span>
          </div>)}
    </div>;
  }

  return <section className="panel" aria-labelledby="command-alerts">
    <div className="panel-heading">
      <h2 id="command-alerts">Command alerts</h2>
      <button className="secondary alert-sound-toggle" type="button"
        aria-pressed={soundEnabled}
        onClick={() => setSoundEnabled(enabled => !enabled)}>
        {soundEnabled ? 'Alert sound on' : 'Enable alert sound'}
      </button>
    </div>
    {!rows.length && <p className="empty">No Tower alerts received.</p>}
    <ul className="command-alert-list" aria-live="polite">{rows.map(([id, alert]) => <li key={id}
      className={`command-alert severity-${alert.severity}${closed.has(id) ? ' resolved' : ''}`}>
      <div className="panel-heading">
        <strong>Severity {alert.severity} · {alert.severity === 0 ? 'Emergency' : alert.severity === 1 ? 'Unsafe separation' : 'Conflict'}</strong>
        <span className="tag">{closed.get(id)?.ended ? 'Ended' : closed.has(id) ? 'Resolved' : 'Active'}</span>
      </div>
      <p>{alert.detail}</p>
      <small title={id}>{alert.event.sent_at} · Ref {id.slice(0, 8)}</small>
      {closed.has(id) && <p>{closed.get(id)?.detail}{closed.get(id)?.time}</p>}
      <button className="secondary" type="button" disabled={acknowledged.has(id) || closed.has(id)}
        onClick={() => {
          setAcknowledged(previous => new Set(previous).add(id));
          void api.acknowledgeAlert(id).catch(() => setAcknowledged(previous => {
            const next = new Set(previous); next.delete(id); return next;
          }));
        }}>
        {acknowledged.has(id) ? 'Acknowledged' : 'Acknowledge alert'}
      </button>
    </li>)}</ul>
  </section>;
}

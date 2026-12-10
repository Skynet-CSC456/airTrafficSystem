import { buildCommandAlerts } from '../commandAlertModel';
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

  const { rows, closed } = buildCommandAlerts(events);

  const lastSeenEvent = useRef<number | null>(null);
  const shouldPlay = !compact && soundEnabled &&
    rows.some(([id]) => !closed.has(id) && !acknowledged.has(id));

  useEffect(() => {
    if (compact) return;
    const audio = audioRef.current;
    if (!audio) return;
    if (!shouldPlay) return;
    audio.loop = true;
    void audio.play().catch(() => undefined);
    return () => {
      audio.pause();
      audio.currentTime = 0;
    };
  }, [compact, shouldPlay]);
  // A correction can finish between dashboard polls. Announce a newly seen
  // separation once even when its opening and resolution arrive together.
  useEffect(() => {
    const previous = lastSeenEvent.current;
    lastSeenEvent.current = Math.max(previous ?? 0, ...events.map(event => event.id));
    const audio = audioRef.current;
    if (!audio || compact || !soundEnabled || shouldPlay || previous === null) return;
    const justResolved = rows.some(([id, alert]) => alert.severity === 1 &&
      alert.event.id > previous && closed.has(id) && !acknowledged.has(id));
    if (justResolved) {
      audio.loop = false;
      audio.currentTime = 0;
      void audio.play().catch(() => undefined);
    }
  }, [events, compact, soundEnabled, shouldPlay, rows, closed, acknowledged]);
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

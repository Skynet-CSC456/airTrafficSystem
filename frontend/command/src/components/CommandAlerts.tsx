import { buildCommandAlerts } from '../commandAlertModel';
import { useEffect, useRef, useState } from 'react';
import { api, type Event } from '../api';

function alertLabel(severity: number) {
  if (severity === 0) return 'Emergency';
  if (severity === 1) return 'Unsafe separation';
  return 'Conflict';
}

export function CommandAlerts({ events, compact = false, acknowledgedAlerts }: { events: Event[]; compact?: boolean; acknowledgedAlerts?: string[] }) {
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set(acknowledgedAlerts ?? []));
  const [soundEnabled, setSoundEnabled] = useState(false);
  const audioRef = useRef<HTMLAudioElement>(null);
  const pending = useRef(false);
  const autoUnlockAttempted = useRef(false);
  useEffect(() => setAcknowledged(new Set(acknowledgedAlerts ?? [])), [acknowledgedAlerts]);

  const { rows, closed } = buildCommandAlerts(events);
  const active = rows.some(([id]) => !closed.has(id) && !acknowledged.has(id));
  const shouldPlay = !compact && soundEnabled && active;
  const shouldPlayRef = useRef(shouldPlay);
  shouldPlayRef.current = shouldPlay;

  function stopAudio(audio: HTMLAudioElement) {
    pending.current = false;
    audio.pause();
    audio.currentTime = 0;
  }

  function playAudio(audio: HTMLAudioElement, prime = false) {
    if (pending.current) return;
    pending.current = true;
    audio.muted = prime;
    void Promise.resolve(audio.play()).then(() => {
      if (prime) {
        if (!shouldPlayRef.current) stopAudio(audio);
        audio.muted = false;
      }
    }).catch(() => {
      if (!pending.current) return;
      pending.current = false;
      audio.muted = false;
      setSoundEnabled(false);
    });
  }

  function enableAudio() {
    const audio = audioRef.current;
    if (!audio) return;
    autoUnlockAttempted.current = true;
    shouldPlayRef.current = active;
    // Start this same media element during the trusted gesture. A later
    // polling update alone may be blocked by the browser's autoplay policy.
    playAudio(audio, !active);
    setSoundEnabled(true);
  }

  useEffect(() => {
    if (compact) return;
    const audio = audioRef.current;
    if (!audio) return;
    if (shouldPlay) playAudio(audio);
    else if (pending.current && !audio.muted) stopAudio(audio);
  }, [compact, shouldPlay]);

  useEffect(() => {
    if (compact || soundEnabled || autoUnlockAttempted.current) return;
    const unlock = (event: globalThis.Event) => {
      if (event.target instanceof Element && event.target.closest('.alert-sound-toggle, .alert-acknowledge')) return;
      enableAudio();
    };
    window.addEventListener('click', unlock, { once: true });
    window.addEventListener('keydown', unlock, { once: true });
    return () => {
      window.removeEventListener('click', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, [compact, soundEnabled, active]);

  useEffect(() => {
    const audio = audioRef.current;
    return () => { if (audio && pending.current) stopAudio(audio); };
  }, []);

  if (compact) {
    const activeRows = rows.filter(([id]) => !closed.has(id));
    return <div className="heading-alert" aria-live="polite">
      {activeRows.length === 0
        ? <span className="heading-alert-clear">No active alerts</span>
        : activeRows.slice(0, 2).map(([id, alert]) => <div className={`heading-alert-item severity-${alert.severity}`} key={id}>
            <strong>{alertLabel(alert.severity)}</strong>
            <span>{alert.detail}</span>
          </div>)}
    </div>;
  }

  return <section className="panel" aria-labelledby="command-alerts">
    <audio ref={audioRef} src="/radar_sound/radar_sound.mp3" loop preload="auto" aria-hidden="true"/>
    <div className="panel-heading">
      <h2 id="command-alerts">Command alerts</h2>
      <button className="secondary alert-sound-toggle" type="button"
        aria-pressed={soundEnabled}
        onClick={() => {
          if (soundEnabled) {
            if (audioRef.current) stopAudio(audioRef.current);
            setSoundEnabled(false);
          } else {
            enableAudio();
          }
        }}>
        {soundEnabled ? 'Alert sound on' : 'Enable alert sound'}
      </button>
    </div>
    {!rows.length && <p className="empty">No Tower alerts received.</p>}
    <ul className="command-alert-list" aria-live="polite">{rows.map(([id, alert]) => <li key={id}
      className={`command-alert severity-${alert.severity}${closed.has(id) ? ' resolved' : ''}`}>
      <div className="panel-heading">
        <strong>Severity {alert.severity} · {alertLabel(alert.severity)}</strong>
        <span className="tag">{closed.get(id)?.ended ? 'Ended' : closed.has(id) ? 'Resolved' : 'Active'}</span>
      </div>
      <p>{alert.detail}</p>
      <small title={id}>{alert.event.sent_at} · Ref {id.slice(0, 8)}</small>
      {closed.has(id) && <p>{closed.get(id)?.detail}{closed.get(id)?.time}</p>}
      <button className="secondary alert-acknowledge" type="button" disabled={acknowledged.has(id) || closed.has(id)}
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
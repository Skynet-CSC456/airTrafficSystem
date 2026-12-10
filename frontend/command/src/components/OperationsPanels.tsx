import { useState } from 'react';
import { naturalOrder, runwayVisualState } from './airportLayout';
import { api, type Decision, type Runway } from '../api';
export function RunwayPanel({ runways, busy, execute, now = Date.now() }: { now?: number; runways: Runway[]; busy: boolean; execute: (action: () => Promise<unknown>) => Promise<void> }) {
  const [runwayId, setRunwayId] = useState('R11');
  return <section className="panel"><span className="eyebrow">TOWER / INVENTORY</span><h2>Runway control</h2><div className="runway-grid">{[...runways].sort((a,b) => naturalOrder(a.id,b.id)).map(r => {
    const state = runwayVisualState(r);
    const deadline = r.available ? null : r.release_eligible_at;
    const clearing = deadline != null;
    const seconds = clearing ? Math.max(0, Math.ceil(deadline - now / 1000)) : 0;
    return <div key={r.id} className={'runway ' + state}><strong>{r.id}</strong><span>{r.available ? 'Available' : clearing ? 'Clearing' : 'Occupied'}</span>{clearing && <small>{seconds ? `Release eligible in ${seconds}s` : 'Awaiting Tower release'}</small>}{!r.available && r.aircraft_id && <small>{r.aircraft_id}</small>}</div>;
  })}</div><form className="inline" onSubmit={e => { e.preventDefault(); void execute(() => api.addRunway(runwayId)); }}><label>New runway ID<input required value={runwayId} onChange={e => setRunwayId(e.target.value)}/></label><button disabled={busy}>Add runway</button></form><p className="muted">Adds a mixed-use runway to this airport and asks Tower to reconsider its FIFO queue.</p></section>;
}
export function QueuePanel({ queue, emergencies = [] }: { queue: Decision[]; emergencies?: string[] }) {
  return <section className="panel"><span className="eyebrow">TOWER / PERSISTENT FIFO</span><h2>Waiting queue <span className="count">{queue.length}</span></h2>{queue.length ? <ol className="queue">{queue.map(d => <li key={d.request_id}><strong>{d.queue_position}. {d.aircraft_id}{emergencies.includes(d.aircraft_id) && <> <span className="tag emergency">EMERGENCY</span></>}</strong><span>{d.operation === 'landing' ? 'Landing' : 'Departure'} · Waiting for runway</span></li>)}</ol> : <p className="empty">No aircraft waiting.</p>}</section>;
}

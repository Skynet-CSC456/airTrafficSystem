import { useAirportView } from '../useAirportView';
import { naturalOrder, airportProjection, aircraftLabels, runwayVisualState } from './airportLayout';
import { showOnMap } from '../presentation';
import type { Airport, Aircraft, Point } from '../api';
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
type MarkerPosition = { point: Point; dx: number; dy: number };
type SeparationAnimation = { from: MarkerPosition; to: Point; startedAt: number };
const CORRECTION_DURATION_MS = 12000;

function offsetMarker(value: number, offset: number, min: number, max: number) {
  const clamped = Math.max(min, Math.min(max, value));
  return Math.max(min, Math.min(max, clamped + offset));
}

function canAnimateCorrection(aircraft: Aircraft) {
  return aircraft.status === 'Airborne' || aircraft.status === 'Landing';
}

export function AirportMap({ airport, aircraft, positions = {}, now = Date.now(), alertBox }: { airport: Airport; aircraft: Aircraft[]; positions?: Record<string, Point>; now?: number; alertBox?: ReactNode }) {
  const navigation = useAirportView();
  const { zoom } = navigation;
  const observations = useRef(new Map<string, Aircraft>());
  const displayed = useRef(new Map<string, MarkerPosition>());
  const [animations, setAnimations] = useState(new Map<string, SeparationAnimation>());
  const byId = new Map(aircraft.map(track => [track.id, track]));
  // Existing markers keep their place when a newly seen ID joins an overlap.
  const arrivalOrder = [...new Set([...observations.current.keys(), ...byId.keys()])];
  useLayoutEffect(() => {
    const next = new Map(animations);
    for (const [id, animation] of next) {
      const current = byId.get(id);
      if (!current || !canAnimateCorrection(current) || Object.hasOwn(positions, id) ||
          now >= animation.startedAt + CORRECTION_DURATION_MS) next.delete(id);
    }
    for (const current of aircraft) {
      const previous = observations.current.get(current.id);
      const from = displayed.current.get(current.id);
      if (previous && from && canAnimateCorrection(previous) && canAnimateCorrection(current)
          && !Object.hasOwn(positions, current.id) &&
          (previous.latitude !== current.latitude || previous.longitude !== current.longitude)) {
        next.set(current.id, { from, to: current, startedAt: Date.now() });
      }
    }
    observations.current = new Map(arrivalOrder.flatMap(id => {
      const track = byId.get(id);
      return track ? [[id, track] as const] : [];
    }));
    if (next.size !== animations.size || [...next].some(([id, animation]) => animations.get(id) !== animation))
      setAnimations(next);
  });

  const { x, y } = airportProjection(airport);
  const left = x(airport.geometry.west), top = y(airport.geometry.north);
  const width = x(airport.geometry.east) - left, height = y(airport.geometry.south) - top;
  const ordered = [...airport.runways].sort((a, b) => naturalOrder(a.id, b.id));
  const visible = aircraft.filter(a => showOnMap(a,now)).sort((a,b)=>a.id.localeCompare(b.id));
  const visibleById = new Map(visible.map(track => [track.id, track]));
  const markers = visible.map(a => {
    const lifecyclePosition = Object.hasOwn(positions, a.id) ? positions[a.id] : undefined;
    const peers = arrivalOrder.filter(id => {
      const other = visibleById.get(id);
      return other && other.status !== 'Parked' && other.latitude === a.latitude && other.longitude === a.longitude;
    });
    const rank = lifecyclePosition ? 0 : Math.max(0, peers.indexOf(a.id));
    const baseX = x(a.longitude), baseY = y(a.latitude);
    // Offset after clamping, and fan inward at the right/bottom edges.
    const dx = (rank % 4) * (baseX > 940 ? -14 : 14);
    const dy = Math.floor(rank / 4) * (baseY > 506 ? -22 : 22);
    let marker: MarkerPosition = { point: lifecyclePosition ?? a, dx, dy };
    const correction = animations.get(a.id);
    if (!lifecyclePosition && canAnimateCorrection(a) &&
        correction?.to.latitude === a.latitude && correction.to.longitude === a.longitude) {
      const fraction = Math.max(0, Math.min(1, (now - correction.startedAt) / CORRECTION_DURATION_MS));
      const eased = fraction * fraction * (3 - 2 * fraction);
      const { from } = correction;
      marker = {
        point: {
          latitude: from.point.latitude + (a.latitude - from.point.latitude) * eased,
          longitude: from.point.longitude + (a.longitude - from.point.longitude) * eased,
        },
        dx: from.dx + (dx - from.dx) * eased,
        dy: from.dy + (dy - from.dy) * eased,
      };
    }
    return { a, id: a.id, marker,
      x: offsetMarker(x(marker.point.longitude), marker.dx, 18, 982),
      y: offsetMarker(y(marker.point.latitude), marker.dy, 28, 572) };
  });
  useLayoutEffect(() => {
    displayed.current = new Map(markers.map(({ id, marker }) => [id, marker]));
  });
  const labels=aircraftLabels(markers,ordered.flatMap(r=>r.points ? [{x:x(r.points[0].longitude)-9,y:y(r.points[1].latitude)+22,width:Math.max(26,r.id.length*8),height:18}] : []),zoom);
  return <section className="panel map-panel"><div className="panel-heading map-panel-heading"><div><span className="eyebrow">SECTOR 01 / LIVE AIRSPACE</span><h2>{airport.name}</h2></div>{alertBox && <div className="heading-alert-slot">{alertBox}</div>}<span className="badge">{airport.runways.length} RUNWAYS</span></div>
    <div className="actions zoom"><button onClick={navigation.zoomIn}>Zoom In</button><button onClick={navigation.zoomOut}>Zoom Out</button><button onClick={navigation.reset}>Reset View</button><span>{Math.round(zoom * 100)}%</span></div>
    <svg ref={navigation.canvas} viewBox={navigation.viewBox} onPointerDown={navigation.pointerDown} onPointerMove={navigation.pointerMove} onPointerUp={navigation.pointerUp} onPointerCancel={navigation.pointerUp} style={{ touchAction: zoom > 1 ? 'none' : 'pan-y', cursor: zoom > 1 ? 'grab' : 'default' }} role="img" aria-label="Airport boundary, runways and aircraft positions">
      <defs><pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M 40 0 L 0 0 0 40" fill="none" stroke="#232329" strokeWidth="1"/></pattern><path id="plane" d="M0 -13 L3 -4 L13 3 L13 6 L3 3 L3 10 L7 13 L7 15 L0 12 L-7 15 L-7 13 L-3 10 L-3 3 L-13 6 L-13 3 L-3 -4Z"/></defs>
      <rect x="-300" y="-200" width="1600" height="1000" fill="url(#grid)"/>
      <rect x={left} y={top} width={width} height={height} fill="#1c1c21" stroke="#dd343b" strokeWidth="2" strokeDasharray="7 5"/>
      <text x={left + 10} y={top + 22} className="map-caption">SKYNET / DEMO BOUNDARY</text>
      {ordered.map((r, i) => {
        const points = r.points;
        if (!points) return <g key={r.id}><text x={left + 12} y={top + 50 + i * 16} className="map-caption">{r.id} · awaiting backend layout</text></g>;
        const rx = x(points[0].longitude), ry = y(points[0].latitude), end = y(points[1].latitude);
        const state = runwayVisualState(r);
        return <g key={r.id} data-runway={r.id} data-runway-state={state}><title>{r.id}: {state} — {r.aircraft_id || 'no aircraft'}</title><rect x={rx - 5} y={ry} width="10" height={end - ry} fill={state === 'available' ? '#303039' : state === 'clearing' ? '#54432e' : '#751f29'} stroke={state === 'available' ? '#72727e' : state === 'clearing' ? '#b49a67' : '#ff545e'}/><path d={`M${rx} ${ry + 4} V${end - 4}`} stroke="#ccc" strokeDasharray="5 7"/><text x={rx - 6} y={end + 36} className="map-caption">{r.id}</text></g>;
      })}
      {markers.map(({a,x:px,y:py}) => {
        const label=labels[a.id];
        return <g key={a.id} data-aircraft={a.id} transform={`translate(${px},${py})`}><title>{a.id}: {a.classification}; {a.altitude} m; authoritative {a.latitude}, {a.longitude}</title><circle r="13" fill="none" stroke={a.classification === 'outside' ? '#ef4853' : 'transparent'} strokeWidth="1.5"/><use href="#plane" fill="white" stroke="#111" strokeWidth="1" transform={a.status === 'Landing' && Object.hasOwn(positions, a.id) ? 'scale(.65) rotate(180)' : 'scale(.65)'}/><text x="0" textAnchor="middle" y={label.y+13/zoom-py} style={{fontSize:12/zoom}} textLength={label.width-6/zoom} lengthAdjust="spacingAndGlyphs" className="aircraft-label">{a.id.length > 18 ? a.id.slice(0, 17) + '…' : a.id}</text></g>;
      })}
    </svg><p className="muted">Airport location: {Math.abs(airport.latitude).toFixed(4)}° {airport.latitude >= 0 ? 'N' : 'S'}, {Math.abs(airport.longitude).toFixed(4)}° {airport.longitude >= 0 ? 'E' : 'W'}</p>
  </section>;
}

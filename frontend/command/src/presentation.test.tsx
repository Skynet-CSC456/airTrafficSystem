import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { eventPresentation, showOnMap } from './presentation';
import { EventLog } from './components/EventLog';
import { CommandAlerts } from './components/CommandAlerts';
import type { Aircraft, Decision, Event } from './api';
const decision: Decision = { schema_version:1,request_id:'long-internal-uuid',aircraft_id:'ABC456',airport_id:'SKYNET',operation:'landing',outcome:'completed',runway_id:'R1',queue_position:null,reason:null,timestamp:'2026-11-05T19:40:02Z' };
const event: Event = { id:4,sender:'tower',recipient:'radar',message_type:'runway_completed',content:'raw',metadata:decision,sent_at:'2026-11-05T19:40:02',status:'applied',receipt:null };
describe('recorded event formatting', () => {
  it('uses human descriptions and browser-local time without exposing internal IDs', () => {
    const text=eventPresentation(event);
    expect(text.description).toBe('ABC456 completed landing on R1');
    expect(text.label).toBe('Landing completed');
    expect(text.time).toBe(new Date('2026-11-05T19:40:02Z').toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit',second:'2-digit'}));
    render(<EventLog events={[event]}/>);
    expect(screen.getByText('Tower → Radar')).toBeInTheDocument();
    expect(screen.getByText('Applied')).toBeInTheDocument();
    expect(screen.queryByText(/long-internal-uuid|runway_completed/)).not.toBeInTheDocument();
    expect(event.metadata?.request_id).toBe('long-internal-uuid');
  });
  it.each(['queued','rejected','cleared'] as const)('formats only the recorded %s outcome', outcome => {
    const text=eventPresentation({...event,message_type:'runway_response',metadata:{...decision,outcome,queue_position:2}});
    expect(text.description).not.toContain('completed');
    expect(text.label).toContain(outcome);
  });
  it('preserves failed/received labels and plain text message content', () => {
    expect(eventPresentation({...event,metadata:null,content:'Hello',status:'received'})).toMatchObject({description:'Hello',status:'Received'});
    expect(eventPresentation({...event,status:'failed'}).status).toBe('Failed');
  });
});
it('hides a completed departure at three persisted seconds without deleting or hiding other aircraft', () => {
  const plane={id:'DEPARTED',status:'Departing',departure_completed_at:1000} as Aircraft;
  expect(showOnMap(plane,1002999)).toBe(true);
  expect(showOnMap(plane,1003000)).toBe(false);
  expect(showOnMap({...plane},1009000)).toBe(false); // reopening uses persisted completion
  expect(showOnMap({...plane,status:'Landing'},1009000)).toBe(true);
  expect(showOnMap({...plane,departure_completed_at:null},1009000)).toBe(true);
  expect(plane.status).toBe('Departing');
});

it('shows actual correction coordinates and an authoritative queue move', () => {
  const correction = eventPresentation({ ...event, message_type: 'change_position',
    metadata: { conflict_id: 'sep-1234', aircraft_id: 'B', aircraft_ids: ['A', 'B'],
      observed_position: {latitude: 40.04, longitude: -73.04},
      latitude: 40.14, longitude: -73.14, latitude_step: .1, longitude_step: -.1 } });
  expect(correction.description).toContain('Adjustment +0.1° latitude, -0.1° longitude');
  const move = eventPresentation({ ...event, recipient:'command', message_type:'conflict_resolved',
    metadata: { event_id:'priority-1', aircraft_id:'B', reason:'delay_2h',
      previous_queue_position:3, new_queue_position:2, positions_advanced:1 } });
  expect(move.description).toContain('B moved from position 3 → 2');
});

it('keeps periodic Radar reports individually accessible without grouping other events', () => {
  const report: Event = {...event, id:1, sender:'radar', recipient:'tower', message_type:'conflict',
    content:'Fuel report', metadata:{event_id:'conflict-ABC456-low_fuel-12345678', aircraft_id:'ABC456', reason:'low_fuel'}};
  render(<EventLog events={[report, event, {...report, id:5, sent_at:'2026-11-05T19:40:03'},
    {...report, id:6, metadata:{event_id:'different', aircraft_id:'DEF', reason:'low_fuel'}}]}/>);
  expect(screen.getByText('4 EVENTS')).toBeInTheDocument();
  const summary = screen.getByText('1 earlier report for this conflict');
  const details = summary.closest('details');
  expect(details?.querySelectorAll('article')).toHaveLength(1);
  expect(screen.getAllByText(/Ref 12345678/)).toHaveLength(2);
  expect(screen.getByText('ABC456 completed landing on R1')).toBeInTheDocument();
  expect(screen.queryByText(/Conflict · conflict/)).not.toBeInTheDocument();
});


it('renders the actual Radar separation confirmation beside all three active severities', () => {
  const command = { ...event, recipient:'command', status:'received' };
  const pair = {conflict_id:'d23b6b62-0fb1-4dd9-b7b4-5c3b858985d9', aircraft_ids:['SK11','SK12']};
  const detection: Event = {...command, id:8, message_type:'unsafe_separation', metadata:pair};
  // Radar's real envelope has both identifiers and omits reason and aircraft_id.
  const confirmation = {
    schema_version:1, event_id:'separation-61a8a2e1-a5b3-4333-99b0-be39e6721e54-SK12',
    conflict_id:pair.conflict_id, timestamp:'2026-12-10T23:02:28.144362+00:00',
  };
  const radar: Event = {...event, id:9, sender:'radar', recipient:'tower', status:'processed',
    message_type:'unsafe_separation_resolved', content:'Unsafe Separation resolved: SK12 moved', metadata:confirmation};
  const emergency: Event = {...command, id:11, message_type:'emergency',
    metadata:{event_id:'med-1', aircraft_id:'MED', reason:'sick_passenger', request_id:null}};
  const ordinary: Event = {...command, id:12, message_type:'conflict',
    metadata:{event_id:'fuel-1', aircraft_id:'ORD', reason:'low_fuel'}};
  const events = [detection, radar, emergency, ordinary];
  const dashboard = (items: Event[]) => <><CommandAlerts compact events={items}/><CommandAlerts events={items}/><EventLog events={items}/></>;
  const { rerender } = render(dashboard(events));
  expect(screen.getByText(radar.content)).toBeInTheDocument();
  expect(screen.getByText('Emergency', {exact:true})).toBeInTheDocument();
  expect(screen.getByText('Unsafe separation', {exact:true})).toBeInTheDocument();
  for (const label of ['Severity 0 · Emergency', 'Severity 1 · Unsafe separation', 'Severity 2 · Conflict'])
    expect(screen.getByText(label)).toBeInTheDocument();
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(3);

  rerender(dashboard([...events, {...detection, id:13, message_type:'unsafe_separation_resolved'}]));
  expect(screen.getByText('Resolved', {exact:true})).toBeInTheDocument();
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(2);
});

import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { CommandAlerts } from './CommandAlerts';
import { api, type Event } from '../api';

it('ranks severities and retains a local acknowledgment when Tower resolves the alert', () => {
  const base = { sender:'tower', recipient:'command', status:'received', content:'', receipt:null,
    sent_at:'2026-12-03T20:00:00' };
  const conflict: Event = {...base, id:1, message_type:'conflict',
    metadata:{event_id:'late', aircraft_id:'A', reason:'delay_2h'}};
  const separation: Event = {...base, id:2, message_type:'unsafe_separation',
    metadata:{conflict_id:'separation', aircraft_ids:['A','B']}};
  vi.spyOn(api, 'acknowledgeAlert').mockResolvedValue({} as never);
  const { rerender } = render(<CommandAlerts events={[conflict, separation]}/>);
  expect(screen.getAllByRole('listitem')[0]).toHaveTextContent('Severity 1');
  fireEvent.click(screen.getAllByRole('button', {name:'Acknowledge alert'})[0]);
  rerender(<CommandAlerts events={[conflict, separation, {...separation, id:3, message_type:'unsafe_separation_resolved'}]}/>);
  expect(screen.getAllByRole('listitem')[0]).toHaveTextContent('Severity 2');
  expect(screen.getAllByRole('listitem')[1]).toHaveTextContent('Resolved');
  expect(screen.getByRole('button', {name:'Acknowledged'})).toBeDisabled();
  expect(screen.getByRole('button',{name:'Enable alert sound'})).toBeInTheDocument();
});

it('loops one sound until the last unacknowledged conflict resolves', () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const base = { sender:'tower', recipient:'command', status:'received', content:'', receipt:null,
    sent_at:'2026-12-03T20:00:00' };
  const fuel: Event = {...base, id:1, message_type:'conflict',
    metadata:{event_id:'fuel', aircraft_id:'A', reason:'low_fuel'}};
  const delay: Event = {...base, id:2, message_type:'conflict',
    metadata:{event_id:'delay', aircraft_id:'B', reason:'delay_4h'}};
  const separation: Event = {...base, id:3, message_type:'unsafe_separation',
    metadata:{conflict_id:'nearby', aircraft_ids:['A','C']}};
  const events = [fuel, delay, separation, {...fuel, id:4}];
  const { rerender } = render(<CommandAlerts events={events} acknowledgedAlerts={['nearby']}/>);
  const toggle = screen.getByRole('button', {name:'Enable alert sound'});
  fireEvent.pointerDown(toggle);
  fireEvent.click(toggle);
  expect(play).toHaveBeenCalledTimes(1);
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(3);

  const fuelResolved = {...fuel, id:5, message_type:'conflict_resolved'};
  const radarConfirmation = {...delay, id:6, sender:'radar', recipient:'tower', message_type:'conflict_resolved'};
  rerender(<CommandAlerts events={[...events, fuelResolved, radarConfirmation]} acknowledgedAlerts={['nearby']}/>);
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(2);
  expect(play).toHaveBeenCalledTimes(1);
  expect(pause).not.toHaveBeenCalled();

  rerender(<CommandAlerts events={[...events, fuelResolved, {...delay, id:7, message_type:'conflict_resolved'}]}
    acknowledgedAlerts={['nearby']}/>);
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(1);
  expect(pause).toHaveBeenCalledTimes(1);
  play.mockRestore();
  pause.mockRestore();
});

it.each([
  [undefined, 'Aircraft departed'],
  ['aircraft_landed', 'Aircraft landed'],
] as const)('labels a lifecycle-ended alert (%s) and keeps another conflict active', (reason, detail) => {
  const base = { sender:'tower', recipient:'command', status:'received', content:'', receipt:null,
    sent_at:'2026-12-03T20:00:00' };
  const alert: Event = {...base, id:1, message_type:'unsafe_separation',
    metadata:{conflict_id:'old', aircraft_ids:['S1','WAIT']}};
  const conflict: Event = {...base, id:2, message_type:'conflict',
    metadata:{event_id:'fuel', aircraft_id:'WAIT', reason:'low_fuel'}};
  const ended: Event = {...alert, id:3, message_type:'unsafe_separation_ended',
    metadata:{conflict_id:'old', aircraft_ids:['S1','WAIT'], ended_reason:reason}};
  render(<CommandAlerts events={[alert, conflict, ended]}/>);
  expect(screen.getByText('Ended')).toBeInTheDocument();
  expect(screen.getByText(new RegExp(detail))).toBeInTheDocument();
  expect(screen.getAllByText('Active', {exact:true})).toHaveLength(1);
  expect(screen.queryByText('Resolved', {exact:true})).not.toBeInTheDocument();
});

it.each(['hijacking', 'sick_passenger'])(
  'handles a Tower %s emergency from first alert through resolution',
  (reason) => {
    const base = {
      sender: 'tower', recipient: 'command', status: 'received',
      content: '', receipt: null, sent_at: '2026-12-10T17:00:00',
    };
    const conflict: Event = { ...base, id: 1, message_type: 'conflict',
      metadata: { event_id: 'fuel', aircraft_id: 'B200', reason: 'low_fuel' } };
    const separation: Event = { ...base, id: 2, message_type: 'unsafe_separation',
      metadata: { conflict_id: 'near', aircraft_ids: ['C300', 'D400'] } };
    const emergency: Event = { ...base, id: 3, message_type: 'emergency',
      metadata: { event_id: 'urgent', request_id: 'req1', aircraft_id: 'A123', reason } };
    const events = [conflict, separation, emergency, { ...emergency, id: 4 }];
    const { rerender } = render(<CommandAlerts events={events} />);

    const rows = screen.getAllByRole('listitem');
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent('Severity 0 · Emergency');
    expect(rows[0]).toHaveTextContent(`A123 · ${reason.replaceAll('_', ' ')}`);
    expect(rows[1]).toHaveTextContent('Severity 1 · Unsafe separation');
    expect(rows[2]).toHaveTextContent('Severity 2 · Conflict');

    const resolved = { ...emergency, id: 5, message_type: 'emergency_resolved' };
    rerender(<CommandAlerts events={[...events, resolved]} />);
    const updated = screen.getAllByRole('listitem');
    expect(updated[0]).toHaveTextContent('Severity 1');
    expect(updated[2]).toHaveTextContent('Emergency');
    expect(updated[2]).toHaveTextContent('Resolved');
  }
);

it('shows a pre-landing emergency in both alert displays and shares the looping alarm', () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const acknowledge = vi.spyOn(api, 'acknowledgeAlert').mockResolvedValue({} as never);
  const event: Event = { id:1, sender:'tower', recipient:'command', message_type:'emergency',
    status:'received', content:'Emergency', receipt:null, sent_at:'2026-12-10T17:00:00Z',
    metadata:{event_id:'airborne', aircraft_id:'URGENT', reason:'hijacking', request_id:null} };
  const ordinary: Event = { ...event, id:2, message_type:'conflict',
    metadata:{event_id:'fuel', aircraft_id:'ORD', reason:'low_fuel'} };
  const dashboard = (events: Event[]) => <><CommandAlerts compact events={events}/><CommandAlerts events={events}/></>;
  try {
    const { rerender } = render(dashboard([event, ordinary]));
    expect(screen.getByText('Emergency', {exact:true})).toBeInTheDocument();
    expect(screen.getByText('Severity 0 · Emergency')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name:'Enable alert sound'}));
    expect(play).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getAllByRole('button', {name:'Acknowledge alert'})[0]);
    expect(acknowledge).toHaveBeenCalledWith('airborne');
    expect(screen.getAllByText('Active', {exact:true})).toHaveLength(2);
    rerender(dashboard([event, ordinary, { ...event, id:3, message_type:'emergency_resolved' }]));
    expect(screen.getByText('Resolved', {exact:true})).toBeInTheDocument();
    expect(pause).not.toHaveBeenCalled();
    rerender(dashboard([event, ordinary, { ...event, id:3, message_type:'emergency_resolved' },
      { ...ordinary, id:4, message_type:'conflict_resolved' }]));
    expect(pause).toHaveBeenCalledTimes(1);
  } finally {
    play.mockRestore();
    pause.mockRestore();
    acknowledge.mockRestore();
  }
});

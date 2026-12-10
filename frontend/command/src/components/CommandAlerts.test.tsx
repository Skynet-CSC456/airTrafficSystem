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

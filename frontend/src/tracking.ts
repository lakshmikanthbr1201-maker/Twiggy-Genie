import type { Order } from './api';

const journey = [
  ['placed', 'Order placed'], ['confirmed', 'Order confirmed'], ['accepted', 'Restaurant accepted'],
  ['preparing', 'Food preparation'], ['packing', 'Packing'], ['ready_for_pickup', 'Ready for pickup'],
  ['picked_up', 'Picked up'], ['out_for_delivery', 'On the way'], ['nearing_destination', 'Nearing destination'],
  ['reaching_soon', 'Reaching soon'], ['delivered', 'Delivered'],
] as const;

const exceptions: Readonly<Record<string, string>> = {
  rejected: 'Order rejected', cancelled: 'Order cancelled', delivery_failed: 'Delivery failed',
};
export const journeyLabel = (status: string) =>
  exceptions[status] ?? journey.find(([key]) => key === status)?.[1] ?? status;
export const terminalStatuses = new Set(['delivered', ...Object.keys(exceptions)]);

type Stage = { key: string; label: string; at: string | null; state: 'complete' | 'active' | 'skipped' | 'upcoming' | 'exception' };

export function orderTimeline(order: Order | null): Stage[] {
  const recorded = new Map(order?.status_history.map(event => [event.new_status, event.changed_at]));
  if (order?.confirmed_at) recorded.set('confirmed', order.confirmed_at);
  const latest = journey.reduce((index, [key], next) => recorded.has(key) ? next : index, -1);
  const exception = order && exceptions[order.status];
  const stages: Stage[] = journey.map(([key, label], index) => ({
    key, label, at: recorded.get(key) ?? null,
    state: recorded.has(key)
      ? (index === latest && order && !terminalStatuses.has(order.status) ? 'active' : 'complete')
      : (index < latest ? 'skipped' : 'upcoming'),
  }));
  if (order && exception) stages.splice(latest + 1, 0, {
    key: order.status, label: exception, at: recorded.get(order.status) ?? null, state: 'exception',
  });
  return stages;
}

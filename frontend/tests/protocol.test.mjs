import assert from 'node:assert/strict';
import test from 'node:test';
import { activeQuote, ApiRequestError, apiOrigin, makeApi, quoteReply } from '../src/api.ts';
import { readEvents } from '../src/protocol.ts';
import { orderTimeline } from '../src/tracking.ts';

test('production API configuration accepts a single HTTPS origin', () => {
  assert.equal(apiOrigin(), '');
  assert.equal(apiOrigin('https://api.example.com/'), 'https://api.example.com');
  for (const unsafe of ['http://api.example.com', 'https://api.example.com/path',
    'https://user:pass@api.example.com', 'https://api.example.com?query=1']) {
    assert.throws(() => apiOrigin(unsafe));
  }
});

test('keeps the conversation conflict code and bounds API requests', async t => {
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.ok(options.signal instanceof AbortSignal);
    return Response.json({error: {code: 'conversation_busy', message: 'Another turn is in progress.'}}, {status: 409});
  });
  const api = makeApi(null, () => assert.fail('A conversation conflict is not a session expiry.'));
  await assert.rejects(api('/api/agent/chat'), error =>
    error instanceof ApiRequestError && error.code === 'conversation_busy');
});

test('distinguishes recorded, skipped and unreached stages in the order journey', () => {
  const timestamp = '2026-01-01T12:00:00Z';
  const order = {
    confirmed_at: timestamp, status: 'out_for_delivery',
    status_history: ['placed', 'accepted', 'preparing', 'out_for_delivery'].map(new_status => ({ new_status, changed_at: timestamp })),
  };
  const stages = orderTimeline(order);
  assert.equal(stages.length, 11);
  assert.equal(stages.find(stage => stage.key === 'confirmed').state, 'complete');
  assert.equal(stages.find(stage => stage.key === 'packing').at, null);
  assert.equal(stages.find(stage => stage.key === 'packing').state, 'skipped');
  assert.equal(stages.find(stage => stage.key === 'out_for_delivery').state, 'active');
  assert.equal(stages.find(stage => stage.key === 'delivered').state, 'upcoming');

  const failed = orderTimeline({
    ...order, status: 'delivery_failed', status_history: [...order.status_history, { new_status: 'delivery_failed', changed_at: timestamp }],
  });
  assert.equal(failed.findIndex(stage => stage.key === 'delivery_failed'), 8);
  assert.equal(failed[8].state, 'exception');
  assert.equal(failed[8].at, timestamp);
  assert.equal(failed.some(stage => stage.state === 'active'), false);
});

test('reads fragmented, UTF-8, multiline SSE and preserves trace ordering', async () => {
  const wire = new TextEncoder().encode(':heartbeat\r\n\r\nevent: tool_call\r\ndata: {"tool":"get_menu"}\r\n\r\nevent: delta\ndata: {\ndata: "text":"₹300"}\n\nevent: message\ndata: {"text":"done"}\n\n');
  const stream = new ReadableStream({ start(controller) {
    for (let i = 0; i < wire.length; i += 2) controller.enqueue(wire.slice(i, i + 2));
    controller.close();
  } });
  const events = [];
  await readEvents(new Response(stream, { headers: { 'content-type': 'text/event-stream; charset=utf-8' } }), event => events.push(event));
  assert.deepEqual(events, [
    { event: 'tool_call', data: { tool: 'get_menu' } }, { event: 'delta', data: { text: '₹300' } },
    { event: 'message', data: { text: 'done' } },
  ]);
});

test('rejects non-stream responses', async () => {
  await assert.rejects(readEvents(new Response('{}'), () => assert.fail()), /did not return a chat stream/);
});

test('only shows the quote identified by the unexpired approval challenge', () => {
  const pending = { confirmation_id: 'matching', stage: 2, expires_at: new Date(Date.now() + 60000).toISOString() };
  const quote = { confirmation_id: 'matching' };
  const messages = [{ preview: quote }, { preview: { confirmation_id: 'different' } }];
  assert.equal(activeQuote(messages, pending), quote);
  assert.equal(activeQuote(messages, { ...pending, expires_at: '2000-01-01T00:00:00.000Z' }), null);
  assert.equal(activeQuote(messages, { ...pending, confirmation_id: 'missing' }), null);
  assert.equal(activeQuote(messages, null), null);
});

test('binds typed approval to the latest matching quote', () => {
  const pending = { confirmation_id: 'matching', challenge_id: 'challenge', expires_at: new Date(Date.now() + 60000).toISOString() };
  const quote = { role: 'assistant', preview: { confirmation_id: pending.confirmation_id } };
  assert.equal(quoteReply('Yes!', [quote], pending), 'approve');
  assert.equal(quoteReply('Confirm my order', [quote], pending), 'approve');
  assert.equal(quoteReply('Cancel', [quote], pending), 'decline');
  assert.equal(quoteReply('yes but what is the price', [quote], pending), null);
  assert.equal(quoteReply('Yes', [quote, { role: 'assistant', text: 'Want to see other dishes?' }], pending), null);
  assert.equal(quoteReply('Yes', [quote], { ...pending, expires_at: '2000-01-01T00:00:00Z' }), null);
  assert.equal(quoteReply('Yes', [quote], null), null);
});

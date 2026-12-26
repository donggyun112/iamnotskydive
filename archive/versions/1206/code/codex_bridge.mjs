// Runs codex-direct's session.ts for terra_ws.py. One JSON request per stdin line: {lane, body}.
// One JSON event per stdout line: {lane, event}. The login token never leaves this process.
import { createInterface } from 'node:readline';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const { connect } = await import(pathToFileURL(join(process.argv[2], 'src/session.ts')).href);
const lanes = new Map(); // a session handles one response at a time, so each lane has its own
const emit = (lane, event) => process.stdout.write(JSON.stringify({ lane, event }) + '\n');

// Our history has each reply as text. The session sends only what is new when it gets its own output items back.
function withOutputs(input, replies) {
  let next = 0;
  return input.flatMap((item) => {
    if (item.role !== 'assistant' || typeof item.content !== 'string') return [item];
    const found = replies.findIndex((r, i) => i >= next && r.text.trim() === item.content.trim());
    if (found < 0) return [item];
    next = found + 1;
    return replies[found].output;
  });
}

async function answer(lane, { session, replies }, body) {
  const reply = { text: '', output: [] };
  try {
    for await (const event of session.stream({ ...body, input: withOutputs(body.input, replies) })) {
      if (event.type === 'response.output_text.delta') reply.text += event.delta;
      else if (event.type === 'response.output_item.done') reply.output.push(event.item);
      else if (event.type === 'response.completed' || event.type === 'response.done') replies.push(reply);
      if (event.type === 'response.output_text.delta') emit(lane, { type: event.type, delta: event.delta });
      else if (event.type === 'response.completed' || event.type === 'response.done')
        emit(lane, { type: 'response.completed', response: { id: event.response?.id, usage: event.response?.usage ?? {} } });
      else if (event.type === 'response.incomplete') emit(lane, { type: event.type });
    }
  } catch (err) {
    emit(lane, { type: 'error', error: { code: err.code ?? err.name, status: err.status, message: String(err.message).slice(0, 300) } });
  }
}

for await (const line of createInterface({ input: process.stdin })) {
  const { lane, body } = JSON.parse(line);
  if (!lanes.has(lane)) lanes.set(lane, { session: connect({ sessionId: crypto.randomUUID() }), replies: [], tail: Promise.resolve() });
  const l = lanes.get(lane);
  l.tail = l.tail.then(() => answer(lane, l, body)); // the next request waits until the session is free
}
for (const { session } of lanes.values()) session.close();

export type StreamEvent = { event: string; data: unknown };

function frame(text: string): StreamEvent | null {
  let event = 'message';
  const lines: string[] = [];
  for (const line of text.split(/\r?\n/u)) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    if (line.startsWith('data:')) lines.push(line.slice(5).replace(/^ /u, ''));
  }
  return lines.length ? { event, data: JSON.parse(lines.join('\n')) } : null;
}

export async function readEvents(response: Response, receive: (event: StreamEvent) => void) {
  if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
    throw new Error('Genie did not return a chat stream.');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let separator = /\r?\n\r?\n/u.exec(buffer);
      while (separator) {
        const parsed = frame(buffer.slice(0, separator.index));
        if (parsed) receive(parsed);
        buffer = buffer.slice(separator.index + separator[0].length);
        separator = /\r?\n\r?\n/u.exec(buffer);
      }
      if (buffer.length > 1_000_000) throw new Error('Genie sent an unexpectedly large response.');
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

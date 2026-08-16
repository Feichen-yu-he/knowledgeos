/**
 * Minimal Server-Sent Events parser over a fetch ReadableStream.
 *
 * The stream endpoint is POST-only, so native EventSource cannot be used;
 * the browser reads the response body as a byte stream and this generator
 * turns it into discrete `event:`/`data:` pairs, splitting on blank lines.
 */

export type SseEvent = {
  event: string;
  data: string;
};

export async function* readSseStream(
  stream: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<SseEvent> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  const pending: SseEvent[] = [];

  let buffer = "";
  let eventName = "message";
  let dataLines: string[] = [];

  function processLine(line: string): void {
    if (line === "") {
      if (dataLines.length > 0) {
        pending.push({ event: eventName, data: dataLines.join("\n") });
        eventName = "message";
        dataLines = [];
      }
      return;
    }

    if (line.startsWith(":")) {
      return;
    }

    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim();
      return;
    }

    if (line.startsWith("data:")) {
      const raw = line.slice("data:".length);
      dataLines.push(raw.startsWith(" ") ? raw.slice(1) : raw);
    }
  }

  try {
    while (true) {
      if (signal?.aborted) {
        throw new DOMException("The operation was aborted.", "AbortError");
      }

      const { value, done } = await reader.read();
      if (done) {
        break;
      }

      buffer += decoder.decode(value, { stream: true });

      let lineStart = 0;
      for (let index = 0; index < buffer.length; index += 1) {
        if (buffer[index] !== "\n") {
          continue;
        }
        const raw = buffer.slice(lineStart, index);
        lineStart = index + 1;
        processLine(raw.endsWith("\r") ? raw.slice(0, -1) : raw);
      }
      buffer = buffer.slice(lineStart);

      while (pending.length > 0) {
        yield pending.shift() as SseEvent;
      }
    }

    buffer += decoder.decode();
    if (buffer !== "") {
      const raw = buffer.endsWith("\r") ? buffer.slice(0, -1) : buffer;
      processLine(raw);
      if (dataLines.length > 0) {
        pending.push({ event: eventName, data: dataLines.join("\n") });
      }
      while (pending.length > 0) {
        yield pending.shift() as SseEvent;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

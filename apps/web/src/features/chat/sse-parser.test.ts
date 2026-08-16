import { describe, expect, it } from "vitest";

import { readSseStream, type SseEvent } from "./sse-parser";

const encoder = new TextEncoder();

function streamFrom(text: string): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(text));
      controller.close();
    },
  });
}

function streamFromChunks(chunks: string[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

async function collect(stream: ReadableStream<Uint8Array>, signal?: AbortSignal): Promise<SseEvent[]> {
  const events: SseEvent[] = [];
  for await (const event of readSseStream(stream, signal)) {
    events.push(event);
  }
  return events;
}

describe("readSseStream", () => {
  it("yields discrete events split by blank lines", async () => {
    const text =
      'event: status\ndata: {"stage":"retrieving"}\n\n' +
      'event: delta\ndata: {"text":"hello"}\n\n';

    await expect(collect(streamFrom(text))).resolves.toEqual([
      { event: "status", data: '{"stage":"retrieving"}' },
      { event: "delta", data: '{"text":"hello"}' },
    ]);
  });

  it("handles CRLF line endings", async () => {
    const text = 'event: delta\r\ndata: {"text":"a"}\r\n\r\n';

    await expect(collect(streamFrom(text))).resolves.toEqual([{ event: "delta", data: '{"text":"a"}' }]);
  });

  it("joins multi-line data with newlines", async () => {
    const text = 'event: status\ndata: {"stage":\ndata: "retrieving"}\n\n';

    await expect(collect(streamFrom(text))).resolves.toEqual([{ event: "status", data: '{"stage":\n"retrieving"}' }]);
  });

  it("parses events split across read chunks", async () => {
    const chunks = [
      'event: status\ndata: {"stag',
      'e":"retrieving"}\n\nevent: delta\n',
      'data: {"text":"ok"}\n\n',
    ];

    await expect(collect(streamFromChunks(chunks))).resolves.toEqual([
      { event: "status", data: '{"stage":"retrieving"}' },
      { event: "delta", data: '{"text":"ok"}' },
    ]);
  });

  it("ignores comments and unknown fields", async () => {
    const text = ": keep-alive\nid: 7\nretry: 1000\ndata: payload\n\n";

    await expect(collect(streamFrom(text))).resolves.toEqual([{ event: "message", data: "payload" }]);
  });

  it("defaults the event name to message when omitted", async () => {
    await expect(collect(streamFrom("data: x\n\n"))).resolves.toEqual([{ event: "message", data: "x" }]);
  });

  it("emits a final event without a trailing blank line", async () => {
    await expect(collect(streamFrom('event: completed\ndata: {"done":true}'))).resolves.toEqual([
      { event: "completed", data: '{"done":true}' },
    ]);
  });

  it("throws AbortError when the signal aborts", async () => {
    const controller = new AbortController();
    const stream = new ReadableStream<Uint8Array>({
      start(enqueue) {
        enqueue.enqueue(encoder.encode("event: status\n"));
      },
    });

    const iterator = readSseStream(stream, controller.signal);
    controller.abort();

    await expect(iterator.next()).rejects.toMatchObject({ name: "AbortError" });
  });
});

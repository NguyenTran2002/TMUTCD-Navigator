import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatEvent } from "./contract";
import { parseSseChunks, streamChat } from "./stream";

const encoder = new TextEncoder();

function streamResponse(chunks: string[]): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("parseSseChunks", () => {
  it("parses two complete events that arrive in one chunk", () => {
    const { events, rest } = parseSseChunks('data: {"a":1}\n\ndata: {"b":2}\n\n');
    expect(events).toEqual(['{"a":1}', '{"b":2}']);
    expect(rest).toBe("");
  });

  it("keeps a trailing partial event for the next chunk", () => {
    const { events, rest } = parseSseChunks('data: {"a":1}\n\ndata: {"b":2');
    expect(events).toEqual(['{"a":1}']);
    expect(rest).toBe('data: {"b":2');
  });

  it("rejoins a data line split mid-JSON across chunks", () => {
    const first = parseSseChunks('data: {"type":"answer_delt');
    expect(first.events).toEqual([]);
    const second = parseSseChunks(first.rest + 'a","text":"hi"}\n\n');
    expect(second.events).toEqual(['{"type":"answer_delta","text":"hi"}']);
    expect(second.rest).toBe("");
  });

  it("skips comment lines and fields other than data:", () => {
    const { events } = parseSseChunks(": keep-alive\nevent: message\ndata: {\"a\":1}\n\n");
    expect(events).toEqual(['{"a":1}']);
  });
});

describe("streamChat", () => {
  it("yields the typed events of a stream split across chunks", async () => {
    const text =
      'data: {"type":"run_started","run_id":"r1"}\n\n' +
      'data: {"type":"done","usage":{"input_tokens":1,"output_tokens":1,"cost_usd":0}}\n\n';
    vi.stubGlobal("fetch", vi.fn(async () => streamResponse([text.slice(0, 20), text.slice(20)])));

    const events: ChatEvent[] = [];
    for await (const event of streamChat({ messages: [{ role: "user", content: "hi" }] })) {
      events.push(event);
    }

    expect(events).toEqual([
      { type: "run_started", run_id: "r1" },
      { type: "done", usage: { input_tokens: 1, output_tokens: 1, cost_usd: 0 } },
    ]);
    expect(fetch).toHaveBeenCalledWith("/api/chat", expect.objectContaining({ method: "POST" }));
  });

  it("yields one error event when the API answers non-OK", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("nope", { status: 500 })));

    const events: ChatEvent[] = [];
    for await (const event of streamChat({ messages: [] })) events.push(event);

    expect(events).toEqual([{ type: "error", message: "The API answered HTTP 500." }]);
  });

  it("yields one error event when the network fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }));

    const events: ChatEvent[] = [];
    for await (const event of streamChat({ messages: [] })) events.push(event);

    expect(events).toEqual([{ type: "error", message: "Failed to fetch" }]);
  });
});

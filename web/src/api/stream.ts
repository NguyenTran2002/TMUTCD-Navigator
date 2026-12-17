import type { ChatEvent, ChatRequest } from "./contract";

/**
 * Split a buffer of raw server-sent text into complete event payloads.
 * Events are separated by blank lines and each payload is the value of its
 * `data:` field; the trailing segment (a partial event) comes back as `rest`
 * to be fed forward with the next chunk.
 */
export function parseSseChunks(buffer: string): { events: string[]; rest: string } {
  const segments = buffer.split(/\r?\n\r?\n/);
  const rest = segments.pop() ?? "";
  const events: string[] = [];
  for (const segment of segments) {
    for (const line of segment.split(/\r?\n/)) {
      if (line.startsWith("data:")) {
        events.push(line.slice(5).replace(/^ /, ""));
      }
    }
  }
  return { events, rest };
}

/** POST one chat request and yield the response's events as they arrive. */
export async function* streamChat(
  request: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<ChatEvent> {
  let response: Response;
  try {
    response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal,
    });
  } catch (error) {
    if (!signal?.aborted) yield failureEvent(error);
    return;
  }

  if (!response.ok || response.body === null) {
    yield { type: "error", message: `The API answered HTTP ${response.status}.` };
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let carry = "";
  const payloads = (chunk: string): string[] => {
    const parsed = parseSseChunks(carry + chunk);
    carry = parsed.rest;
    return parsed.events;
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      for (const payload of payloads(decoder.decode(value, { stream: true }))) {
        yield JSON.parse(payload) as ChatEvent;
      }
    }
    for (const payload of payloads(decoder.decode())) {
      yield JSON.parse(payload) as ChatEvent;
    }
  } catch (error) {
    if (!signal?.aborted) yield failureEvent(error);
  } finally {
    reader.releaseLock();
  }
}

function failureEvent(error: unknown): ChatEvent {
  const message =
    error instanceof Error && error.name !== "AbortError"
      ? error.message
      : "The request failed.";
  return { type: "error", message };
}

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatEvent } from "../api/contract";
import ChatPanel from "./ChatPanel";

const encoder = new TextEncoder();

function streamResponse(events: ChatEvent[]): Response {
  const text = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
  const mid = Math.ceil(text.length / 2);
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(text.slice(0, mid)));
        controller.enqueue(encoder.encode(text.slice(mid)));
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

const sampleEvents: ChatEvent[] = [
  { type: "run_started", run_id: "run-1" },
  { type: "step", step_id: "s1", parent_id: null, kind: "tool", title: "Keyword search", status: "running" },
  { type: "step", step_id: "s1", parent_id: null, kind: "tool", title: "Keyword search", status: "done" },
  { type: "answer_delta", text: "The manual requires a STOP sign [[sec-1]] there." },
  { type: "answer_delta", text: "\nRepeat [[sec-1]] and add [[sec-2]] for the plaque." },
  {
    type: "citation",
    id: "sec-1",
    label: "Section 2B.04, Paragraph 4, Sentence 2",
    ptype: "Standard",
    page_label: "87",
    pdf_page: 129,
    spans: [],
    text: "A STOP sign shall be used.",
  },
  {
    type: "citation",
    id: "sec-2",
    label: "Section 2B.04, Paragraph 1",
    ptype: "Guidance",
    page_label: "88",
    pdf_page: 130,
    spans: [],
    text: "The plaque is mounted below the sign.",
  },
  { type: "done", usage: { input_tokens: 10, output_tokens: 5, cost_usd: 0.01 } },
];

function stubStream(events: ChatEvent[]) {
  vi.stubGlobal("fetch", vi.fn(async () => streamResponse(events)));
}

function sentRequest(): { messages: { role: string; content: string; image: string | null }[] } {
  const init = vi.mocked(fetch).mock.calls[0]?.[1];
  return JSON.parse((init?.body ?? "{}") as string);
}

function ask(question: string) {
  const input = screen.getByLabelText("Ask about the Texas MUTCD");
  fireEvent.change(input, { target: { value: question } });
  fireEvent.keyDown(input, { key: "Enter" });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ChatPanel", () => {
  it("streams the answer and renders one chip per citation", async () => {
    stubStream(sampleEvents);
    render(<ChatPanel showCitation={vi.fn()} />);
    ask("Where do I put a STOP sign?");

    expect(await screen.findByText(/requires a STOP sign/)).toBeTruthy();

    // One chip per citation event, with label, ptype tag and page.
    const chips = screen.getAllByRole("button", { name: /^Section / });
    expect(chips).toHaveLength(2);
    expect(
      screen.getByRole("button", {
        name: "Section 2B.04, Paragraph 4, Sentence 2, Standard, page 87",
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Section 2B.04, Paragraph 1, Guidance, page 88" }),
    ).toBeTruthy();
    expect(screen.getByText("Standard")).toBeTruthy();
    expect(screen.getByText("Guidance")).toBeTruthy();

    expect(fetch).toHaveBeenCalledWith("/api/chat", expect.objectContaining({ method: "POST" }));
    expect(sentRequest().messages.at(-1)).toEqual({
      role: "user",
      content: "Where do I put a STOP sign?",
      image: null,
    });
  });

  it("renders [[id]] markers as numbered references, numbered by first appearance", async () => {
    stubStream(sampleEvents);
    render(<ChatPanel showCitation={vi.fn()} />);
    ask("Where do I put a STOP sign?");

    await screen.findByText(/requires a STOP sign/);
    // sec-1 is referenced twice and keeps its number; sec-2 is the second citation.
    expect(
      screen.getAllByRole("button", {
        name: "Citation 1: Section 2B.04, Paragraph 4, Sentence 2",
      }),
    ).toHaveLength(2);
    expect(
      screen.getAllByRole("button", { name: "Citation 2: Section 2B.04, Paragraph 1" }),
    ).toHaveLength(1);
  });

  it("calls showCitation when a chip or a reference is clicked", async () => {
    stubStream(sampleEvents);
    const showCitation = vi.fn();
    render(<ChatPanel showCitation={showCitation} />);
    ask("Where do I put a STOP sign?");

    const chip = await screen.findByRole("button", {
      name: "Section 2B.04, Paragraph 4, Sentence 2, Standard, page 87",
    });
    fireEvent.click(chip);
    expect(showCitation).toHaveBeenCalledWith("sec-1");

    fireEvent.click(
      screen.getByRole("button", { name: "Citation 2: Section 2B.04, Paragraph 1" }),
    );
    expect(showCitation).toHaveBeenCalledWith("sec-2");
  });

  it("sends on Enter and keeps newlines on Shift+Enter", async () => {
    stubStream(sampleEvents);
    render(<ChatPanel showCitation={vi.fn()} />);
    const input = screen.getByLabelText("Ask about the Texas MUTCD");
    fireEvent.change(input, { target: { value: "First line" } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    fireEvent.change(input, { target: { value: "First line\nSecond line" } });
    expect(fetch).not.toHaveBeenCalled();

    fireEvent.keyDown(input, { key: "Enter" });
    await screen.findByText(/requires a STOP sign/);

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(sentRequest().messages.at(-1)).toEqual({
      role: "user",
      content: "First line\nSecond line",
      image: null,
    });
  });

  it("keeps the composer reachable and labelled for screen readers", () => {
    render(<ChatPanel showCitation={vi.fn()} />);

    const input = screen.getByLabelText("Ask about the Texas MUTCD");
    expect(input.tagName).toBe("TEXTAREA");
    expect(input.tabIndex).toBe(0);
    const photo = screen.getByLabelText("Attach a photo");
    expect(photo.tagName).toBe("INPUT");
    expect((photo as HTMLInputElement).accept).toBe("image/*");
  });

  it("shows error events as an alert", async () => {
    stubStream([{ type: "error", message: "Live chat is not available yet." }]);
    render(<ChatPanel showCitation={vi.fn()} />);
    ask("Any news?");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Live chat is not available yet.");

    // The run ended, so the composer is usable again.
    await waitFor(() =>
      expect((screen.getByLabelText("Ask about the Texas MUTCD") as HTMLTextAreaElement).disabled)
        .toBe(false),
    );
  });
});

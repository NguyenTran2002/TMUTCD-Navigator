import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatEvent } from "./api/contract";
import App from "./App";

const encoder = new TextEncoder();

// No real PDF in jsdom: the viewer loads a fake document through pdfjs-dist.
// The mock mimics pdf.js's own API (getViewport takes a parameters object),
// not the smaller interface the hook exposes to components.
vi.mock("pdfjs-dist", () => {
  const page = () => ({
    getViewport: ({ scale }: { scale: number }) => ({
      width: 612 * scale,
      height: 792 * scale,
    }),
    render: () => ({ promise: Promise.resolve(), cancel: () => {} }),
    cleanup: () => {},
  });
  const doc = {
    numPages: 1304,
    getPage: () => Promise.resolve(page()),
    getPageLabels: () => Promise.resolve(Array.from({ length: 1304 }, (_, i) => String(i + 1))),
    cleanup: () => {},
  };
  return {
    GlobalWorkerOptions: { workerSrc: "" },
    getDocument: () => ({ promise: Promise.resolve(doc) }),
  };
});

function streamResponse(events: ChatEvent[]): Response {
  const text = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(text));
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

const chatEvents: ChatEvent[] = [
  { type: "run_started", run_id: "run-1" },
  {
    type: "answer_delta",
    text: "Use a STOP sign [[sec-1]] there, and check [[sec-9]] for the legend.",
  },
  {
    type: "citation",
    id: "sec-1",
    label: "Section 2B.04, Paragraph 4, Sentence 2",
    ptype: "Standard",
    page_label: "87",
    pdf_page: 129,
    spans: [{ page: 129, bbox: [50, 100, 300, 140] }],
    text: "A STOP sign shall be used.",
  },
  { type: "done", usage: { input_tokens: 10, output_tokens: 5, cost_usd: 0.01 } },
];

function stubApi() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/api/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }));
      }
      if (url === "/api/units/sec-9") {
        return new Response(
          JSON.stringify({
            id: "sec-9",
            kind: "paragraph",
            label: "Section 3A.01, Paragraph 1",
            ptype: "Standard",
            section: "3A.01",
            section_title: "Legends",
            text: "A legend shall be mounted below the sign.",
            page_label: "13",
            pdf_page: 55,
            spans: [{ page: 55, bbox: [10, 20, 200, 60] }],
          }),
        );
      }
      return streamResponse(chatEvents);
    }),
  );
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

describe("App", () => {
  it("shows the API version once the health check answers", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ status: "ok", version: "0.1.0" }))),
    );

    render(<App />);

    expect(await screen.findByText("API online · v0.1.0")).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith("/api/health");
  });

  it("says the API is unreachable when the health check fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 502 })));

    render(<App />);

    expect(await screen.findByText("API unreachable")).toBeTruthy();
  });

  it("opens the cited place in the manual pane when a chip is clicked", async () => {
    stubApi();
    render(<App />);
    ask("Where do I put a STOP sign?");

    const chip = await screen.findByRole("button", {
      name: "Section 2B.04, Paragraph 4, Sentence 2, Standard, page 87",
    });
    fireEvent.click(chip);

    // The cited page's slot exists with the page's aspect before any canvas.
    const slot = await screen.findByLabelText("Page 129");
    expect(slot.style.aspectRatio).toBe("612 / 792");

    // The citation's span is drawn as a box in percentages of the page.
    const box = await waitFor(() => {
      const found = slot.querySelector<HTMLElement>(".viewer-box");
      if (found === null) throw new Error("no highlight box yet");
      return found;
    });
    // The inline style is serialised to five decimal places by the DOM.
    expect(parseFloat(box.style.left)).toBeCloseTo((50 / 612) * 100, 4);
    expect(parseFloat(box.style.top)).toBeCloseTo((100 / 792) * 100, 4);
    expect(parseFloat(box.style.width)).toBeCloseTo((250 / 612) * 100, 4);
    expect(parseFloat(box.style.height)).toBeCloseTo((40 / 792) * 100, 4);

    // The viewer heading is focused so a screen reader announces the region.
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Manual" }));
  });

  it("looks up an unknown citation id through the units API", async () => {
    stubApi();
    render(<App />);
    ask("What legend goes below a STOP sign?");

    // [[sec-9]] arrived in the answer without a citation event, so the id is
    // not known to the chat and falls back to the units endpoint.
    const reference = await screen.findByRole("button", { name: "Citation 2" });
    fireEvent.click(reference);

    const slot = await screen.findByLabelText("Page 55");
    await waitFor(() => expect(slot.querySelector(".viewer-box")).not.toBeNull());
    expect(fetch).toHaveBeenCalledWith("/api/units/sec-9");
  });
});

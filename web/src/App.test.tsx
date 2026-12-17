import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";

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
});

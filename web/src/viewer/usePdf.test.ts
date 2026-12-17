import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { usePdf, type PdfDocument, type PdfLoader, type PdfState } from "./usePdf";

function makeDoc(numPages = 3, labelDelayMs = 0): PdfDocument {
  const labels = Array.from({ length: numPages }, (_, i) => String(i + 1));
  return {
    numPages,
    getPage: (index) =>
      Promise.resolve({
        getViewport: (scale) =>
          index === 2
            ? { width: 800 * scale, height: 600 * scale }
            : { width: 612 * scale, height: 792 * scale },
        render: () => ({ promise: Promise.resolve(), cancel: () => {} }),
        cleanup: () => {},
      }),
    getPageLabels: () =>
      labelDelayMs > 0
        ? new Promise<string[]>((resolve) => {
            setTimeout(() => resolve(labels), labelDelayMs);
          })
        : Promise.resolve(labels),
    cleanup: () => {},
  };
}

function readyOf(state: PdfState): Extract<PdfState, { state: "ready" }> {
  if (state.state !== "ready") throw new Error(`expected ready, got ${state.state}`);
  return state;
}

describe("usePdf", () => {
  it("loads through the given loader and resolves sizes for every page", async () => {
    // Labels arrive late so the first-size state is observable.
    const loader: PdfLoader = vi.fn(async () => makeDoc(3, 100));
    const { result } = renderHook(() => usePdf("/api/manual.pdf", loader));

    expect(result.current.state).toBe("loading");
    expect(loader).toHaveBeenCalledWith("/api/manual.pdf");

    await waitFor(() => expect(result.current.state).toBe("ready"));
    // The first page's size is available before the rest arrive.
    expect(readyOf(result.current).sizes).toHaveLength(1);
    expect(readyOf(result.current).labels).toBeNull();

    await waitFor(() => {
      const state = readyOf(result.current);
      if (state.sizes.length !== 3) throw new Error("remaining sizes pending");
    });
    const ready = readyOf(result.current);
    expect(ready.sizes).toEqual([
      { width: 612, height: 792 },
      { width: 800, height: 600 },
      { width: 612, height: 792 },
    ]);
    expect(ready.labels).toEqual(["1", "2", "3"]);
  });

  it("reports a message when the document cannot load", async () => {
    const loader: PdfLoader = async () => {
      throw new Error("HTTP 404");
    };
    const { result } = renderHook(() => usePdf("/api/manual.pdf", loader));

    await waitFor(() => expect(result.current.state).toBe("error"));
    expect(result.current).toEqual({ state: "error", message: "HTTP 404" });
  });

  it("cleans the document up when the hook unmounts", async () => {
    const doc = makeDoc(2);
    const cleanup = vi.spyOn(doc, "cleanup");
    // A stable loader: a new function per render would re-run the effect forever.
    const loader: PdfLoader = async () => doc;
    const { result, unmount } = renderHook(() => usePdf("/api/manual.pdf", loader));

    await waitFor(() => expect(result.current.state).toBe("ready"));
    unmount();
    expect(cleanup).toHaveBeenCalled();
  });
});

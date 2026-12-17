import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ManualViewer, { nearestPageIndex, type CitationTarget } from "./ManualViewer";
import type { PdfDocument, PdfLoader } from "./usePdf";

function makeDoc(numPages: number, labels: string[] | null): PdfDocument {
  return {
    numPages,
    getPage: () =>
      Promise.resolve({
        getViewport: (scale) => ({ width: 612 * scale, height: 792 * scale }),
        render: () => ({ promise: Promise.resolve(), cancel: () => {} }),
        cleanup: () => {},
      }),
    getPageLabels: () => Promise.resolve(labels),
    cleanup: () => {},
  };
}

class FakeIntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  observed = new Set<Element>();

  constructor(
    public callback: IntersectionObserverCallback,
    public options?: IntersectionObserverInit,
  ) {
    FakeIntersectionObserver.instances.push(this);
  }

  observe(el: Element): void {
    this.observed.add(el);
  }

  unobserve(el: Element): void {
    this.observed.delete(el);
  }

  disconnect(): void {
    this.observed.clear();
  }

  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }

  trigger(el: Element, isIntersecting: boolean): void {
    const entry = {
      target: el,
      isIntersecting,
      intersectionRatio: isIntersecting ? 1 : 0,
      boundingClientRect: null,
      intersectionRect: null,
      rootBounds: null,
      time: 0,
    } as unknown as IntersectionObserverEntry;
    this.callback([entry], this as unknown as IntersectionObserver);
  }
}

type ScrollCall = { el: Element; options?: ScrollIntoViewOptions };
const scrollCalls: ScrollCall[] = [];
let originalScrollIntoView: typeof Element.prototype.scrollIntoView;

beforeEach(() => {
  FakeIntersectionObserver.instances = [];
  scrollCalls.length = 0;
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
  originalScrollIntoView = Element.prototype.scrollIntoView;
  // scrollIntoView is a method: the element arrives as `this`, not as an argument.
  Element.prototype.scrollIntoView = function (
    this: Element,
    options?: ScrollIntoViewOptions,
  ) {
    scrollCalls.push({ el: this, options });
  };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Element.prototype.scrollIntoView = originalScrollIntoView;
});

// Let the fake document load and all effects settle.
async function settle(): Promise<void> {
  await act(async () => {});
}

function slots(region: HTMLElement): HTMLDivElement[] {
  return Array.from(region.querySelectorAll<HTMLDivElement>(".viewer-page"));
}

describe("ManualViewer", () => {
  it("gives every slot the page's aspect ratio before any canvas renders", async () => {
    const loader: PdfLoader = () => Promise.resolve(makeDoc(5, null));
    render(<ManualViewer target={null} url="/fake.pdf" loader={loader} />);
    await settle();

    const region = screen.getByRole("region", { name: "Manual pages" });
    const slotList = slots(region);
    expect(slotList).toHaveLength(5);
    expect(slotList[0].getAttribute("aria-label")).toBe("Page 1");
    // Intrinsic size from the page dimensions: no canvas yet, no layout shift.
    expect(slotList[0].style.width).toBe("612px");
    expect(slotList[0].style.aspectRatio).toBe("612 / 792");
    expect(region.querySelectorAll(".viewer-canvas")).toHaveLength(0);

    const io = FakeIntersectionObserver.instances.at(-1);
    expect(io?.observed).toContain(slotList[0]);

    io?.trigger(slotList[1], true);
    await waitFor(() => expect(region.querySelectorAll(".viewer-canvas")).toHaveLength(1));
    // A slot far away from the viewport stays unrendered.
    io?.trigger(slotList[4], true);
    expect(slotList[4].querySelector(".viewer-canvas")).toBeNull();
  });

  it("scrolls to the cited page, centres its first box and focuses the heading", async () => {
    const target: CitationTarget = {
      id: "section-2B.04-paragraph-4",
      pdfPage: 3,
      spans: [
        { page: 3, bbox: [10, 20, 110, 40] },
        { page: 3, bbox: [12, 50, 112, 70] },
        { page: 4, bbox: [20, 30, 120, 60] },
      ],
    };
    const loader: PdfLoader = () => Promise.resolve(makeDoc(5, null));
    render(<ManualViewer target={target} url="/fake.pdf" loader={loader} />);
    await settle();

    const region = screen.getByRole("region", { name: "Manual pages" });
    const slotList = slots(region);
    expect(screen.getByRole("heading", { name: "Manual" })).toBe(document.activeElement);

    expect(scrollCalls).toHaveLength(2);
    expect(scrollCalls[0].el).toBe(slotList[2]);
    expect(scrollCalls[0].options).toEqual({ block: "start" });
    const firstBox = slotList[2].querySelector<HTMLElement>(".viewer-box");
    expect(scrollCalls[1].el).toBe(firstBox);
    expect(scrollCalls[1].options).toEqual({ block: "center" });

    expect(slotList[2].querySelectorAll(".viewer-box")).toHaveLength(2);
    expect(slotList[3].querySelectorAll(".viewer-box")).toHaveLength(1);
    expect(slotList[0].querySelectorAll(".viewer-box")).toHaveLength(0);
    // The inline style is serialised to five decimal places by the DOM.
    expect(parseFloat(firstBox!.style.left)).toBeCloseTo((10 / 612) * 100, 4);
    expect(parseFloat(firstBox!.style.top)).toBeCloseTo((20 / 792) * 100, 4);
  });

  it("shows the nearest page and jumps to a printed label or a page number", async () => {
    const loader: PdfLoader = () => Promise.resolve(makeDoc(5, ["i", "ii", "iii", "iv", "v"]));
    render(<ManualViewer target={null} url="/fake.pdf" loader={loader} />);
    await settle();

    const region = screen.getByRole("region", { name: "Manual pages" });
    expect(screen.getByText("Page i (1 of 5)")).toBeTruthy();

    const goto = screen.getByLabelText("Go to page") as HTMLInputElement;
    fireEvent.change(goto, { target: { value: "iii" } });
    fireEvent.submit(goto.form as HTMLFormElement);
    expect(scrollCalls.at(-1)?.el).toBe(slots(region)[2]);
    expect(scrollCalls.at(-1)?.options).toEqual({ block: "start" });
    expect(screen.getByText("Page iii (3 of 5)")).toBeTruthy();

    fireEvent.change(goto, { target: { value: "4" } });
    fireEvent.submit(goto.form as HTMLFormElement);
    expect(scrollCalls.at(-1)?.el).toBe(slots(region)[3]);
    expect(scrollCalls.at(-1)?.options).toEqual({ block: "start" });
  });

  it("scales page slots with the zoom controls", async () => {
    const loader: PdfLoader = () => Promise.resolve(makeDoc(2, null));
    render(<ManualViewer target={null} url="/fake.pdf" loader={loader} />);
    await settle();

    const region = screen.getByRole("region", { name: "Manual pages" });
    const pageSlot = () => region.querySelector<HTMLElement>(".viewer-page")!;
    const base = parseFloat(pageSlot().style.width);
    expect(base).toBe(612);

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await waitFor(() =>
      expect(parseFloat(pageSlot().style.width)).toBeCloseTo(base * 1.25, 1),
    );

    fireEvent.click(screen.getByRole("button", { name: "Fit to width" }));
    await waitFor(() => expect(parseFloat(pageSlot().style.width)).toBeCloseTo(base, 1));
  });

  it("shows an alert when the document cannot load", async () => {
    const loader: PdfLoader = () => Promise.reject(new Error("HTTP 404"));
    render(<ManualViewer target={null} url="/fake.pdf" loader={loader} />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("HTTP 404");
  });
});

describe("nearestPageIndex", () => {
  it("picks the slot whose top is closest to the visible top", () => {
    const tops = [0, 800, 1600, 2400];
    expect(nearestPageIndex(tops, 0)).toBe(0);
    expect(nearestPageIndex(tops, 700)).toBe(1);
    expect(nearestPageIndex(tops, 900)).toBe(1);
    expect(nearestPageIndex(tops, 1700)).toBe(2);
    expect(nearestPageIndex(tops, 4000)).toBe(3);
  });
});
